package main

import (
	"context"
	"log"
	"net/http"
	"slices"
	"strings"
	"sync"
	"time"

	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
)

// Her groups, only once she said yes to it in Confío (Django's /groups call; bridge_link.groups). Until then a
// group message is dropped here, before the queue, as it always was. Only new messages: the history WhatsApp
// hands a new device never carries a group's (past), since a pairing always starts with groups off. Text only, like a one-to-one chat: the
// group's name, who wrote it, and whether it was said to her (a mention, or a reply to something she wrote).

// groupNames: what each of her groups is called, asked from WhatsApp once (all of them in one query) and again
// for a group it does not know (she joined one since). Guarded by its own lock: events arrive on many goroutines.
type groupNames struct {
	mu     sync.Mutex
	names  map[string]string
	asked  time.Time            // the last whole listing
	missed map[string]time.Time // a group WhatsApp gave no name for: not asked again for a while
}

const (
	groupListEvery = 6 * time.Hour // a renamed group is called by its new name within this
	groupMissFor   = time.Hour
)

func (g *groupNames) get(jid string) (string, bool) {
	g.mu.Lock()
	defer g.mu.Unlock()
	name, ok := g.names[jid]
	return name, ok
}

func (g *groupNames) fill(all map[string]string, now time.Time) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.names, g.asked, g.missed = all, now, map[string]time.Time{}
}

func (g *groupNames) stale(now time.Time) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.names == nil || now.Sub(g.asked) > groupListEvery
}

// mayAsk: one group not in the listing is asked for by itself, at most once per groupMissFor.
func (g *groupNames) mayAsk(jid string, now time.Time) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	if at, ok := g.missed[jid]; ok && now.Sub(at) < groupMissFor {
		return false
	}
	if g.missed == nil {
		g.missed = map[string]time.Time{}
	}
	g.missed[jid] = now
	return true
}

func (g *groupNames) set(jid, name string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.names == nil {
		g.names = map[string]string{}
	}
	g.names[jid] = name
}

// listGroups: every group she is in, by name. One query to WhatsApp.
func (d *device) listGroups(ctx context.Context) (int, error) {
	groups, err := d.client.GetJoinedGroups(ctx)
	if err != nil {
		return 0, err
	}
	all := map[string]string{}
	for _, group := range groups {
		if group != nil {
			all[group.JID.ToNonAD().String()] = group.Name
		}
	}
	d.groupNames.fill(all, time.Now())
	return len(all), nil
}

// groupName: what the group is called, or "" when WhatsApp does not say (Django then calls it "un grupo").
func (d *device) groupName(ctx context.Context, jid types.JID) string {
	key := jid.ToNonAD().String()
	now := time.Now()
	if d.groupNames.stale(now) {
		work, done := context.WithTimeout(ctx, 20*time.Second)
		if _, err := d.listGroups(work); err != nil {
			d.groupNames.fill(map[string]string{}, now) // not asked again for every message meanwhile
		}
		done()
	}
	if name, ok := d.groupNames.get(key); ok {
		return name
	}
	if !d.groupNames.mayAsk(key, now) {
		return ""
	}
	work, done := context.WithTimeout(ctx, 10*time.Second)
	defer done()
	info, err := d.client.GetGroupInfo(work, jid.ToNonAD())
	if err != nil || info == nil {
		return ""
	}
	d.groupNames.set(key, info.Name)
	return info.Name
}

// groupMessage: a new text message of one of her groups, as Django gets it, or false. `author` names who wrote
// it (as she saved them, else as they call themselves). Never an edit, a view-once, something without text, or
// what looks like a code or a password.
func groupMessage(groupName func(types.JID) string, author func(types.MessageInfo) string, evt *events.Message,
	own ...string) (map[string]any, bool) {
	info := evt.Info
	if !info.IsGroup || info.Chat.Server != types.GroupServer || evt.IsEdit || evt.IsViewOnce || info.Timestamp.IsZero() {
		return nil, false
	}
	text := strings.ReplaceAll(textOf(evt.Message), "\x00", "")
	if strings.TrimSpace(text) == "" || looksPrivate(text) {
		return nil, false
	}
	if runes := []rune(text); len(runes) > 1000 {
		text = string(runes[:1000])
	}
	chat := info.Chat.ToNonAD()
	sender := ""
	if !info.IsFromMe {
		sender = strings.ReplaceAll(author(asSender(info)), "\x00", "")
	}
	return map[string]any{
		"chat": chat.String(), "name": strings.ReplaceAll(groupName(chat), "\x00", ""), "group": true,
		"sender": sender, "phone": "", "text": text, "id": string(info.ID), "at": info.Timestamp.Unix(),
		"from_me": info.IsFromMe, "to_me": !info.IsFromMe && saidToHer(evt.Message, own...),
	}, true
}

// asSender: the message as if its chat were the person who wrote it, so nameFrom names that person.
func asSender(info types.MessageInfo) types.MessageInfo {
	one := info
	one.Chat = info.Sender.ToNonAD()
	one.IsGroup = false
	one.IsFromMe = false
	one.RecipientAlt = types.EmptyJID
	return one
}

// saidToHer: the message mentions her, or answers something she wrote.
func saidToHer(m *waE2E.Message, own ...string) bool {
	var ctx *waE2E.ContextInfo
	switch {
	case m == nil:
		return false
	case m.GetExtendedTextMessage() != nil:
		ctx = m.GetExtendedTextMessage().GetContextInfo()
	case m.GetImageMessage() != nil:
		ctx = m.GetImageMessage().GetContextInfo()
	case m.GetVideoMessage() != nil:
		ctx = m.GetVideoMessage().GetContextInfo()
	case m.GetDocumentMessage() != nil:
		ctx = m.GetDocumentMessage().GetContextInfo()
	}
	if ctx == nil {
		return false
	}
	hers := func(value string) bool {
		jid, err := types.ParseJID(value)
		return err == nil && jid.User != "" && slices.Contains(own, jid.User)
	}
	if ctx.GetQuotedMessage() != nil && hers(ctx.GetParticipant()) {
		return true
	}
	return slices.ContainsFunc(ctx.GetMentionedJID(), hers)
}

// readsGroups: whether this link's groups are passed on.
func (b *bridge) readsGroups(d *device) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return d.groups
}

// setGroups: Django's word that she wants her groups read (or no longer). Only for that pairing. Turning it off
// also drops what is still waiting in the queue. The count of her groups, or -1 when WhatsApp did not say.
func (b *bridge) setGroups(ctx context.Context, link, grant string, on bool) (int, bool) {
	d := b.get(link)
	if d == nil || d.grant != grant {
		return 0, false
	}
	if _, err := b.db.ExecContext(ctx, `UPDATE bridge_link SET groups = $3, updated_at = now()
		WHERE link = $1 AND grant_id = $2`, link, grant, on); err != nil {
		log.Printf("link %s: groups not saved: %v", link, err)
		return 0, false
	}
	b.mu.Lock()
	d.groups = on
	paired := d.paired
	b.mu.Unlock()
	if !on {
		if _, err := b.db.ExecContext(ctx, `DELETE FROM bridge_event WHERE link = $1 AND grant_id = $2
			AND kind = 'message' AND data->>'group' = 'true'`, link, grant); err != nil {
			log.Printf("link %s: queued group messages not dropped: %v", link, err)
		}
		return 0, true
	}
	count := -1
	if paired && d.client.IsConnected() {
		work, done := context.WithTimeout(ctx, 20*time.Second)
		if n, err := d.listGroups(work); err == nil {
			count = n
		}
		done()
	}
	return count, true
}

func (b *bridge) groupRoutes(mux *http.ServeMux) {
	mux.HandleFunc("POST /groups", func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			Link  string `json:"link"`
			Grant string `json:"grant"`
			On    bool   `json:"on"`
		}
		if !decode(w, r, &req) || req.Link == "" || req.Grant == "" {
			return
		}
		started := time.Now()
		count, ok := b.setGroups(r.Context(), req.Link, req.Grant, req.On)
		log.Printf("op=groups link=%s on=%v ms=%d ok=%v", req.Link, req.On, time.Since(started).Milliseconds(), ok)
		if !ok {
			reply(w, http.StatusConflict, map[string]any{"error": "not_linked"})
			return
		}
		reply(w, http.StatusOK, map[string]any{"ok": true, "groups": count})
	})
}
