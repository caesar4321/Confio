package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/lib/pq"
	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/proto/waHistorySync"
	"go.mau.fi/whatsmeow/proto/waWeb"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
)

type httpDoer interface {
	Do(*http.Request) (*http.Response, error)
}

func defaultHTTP() httpDoer { return &http.Client{Timeout: 20 * time.Second} }

func (b *bridge) enqueue(ctx context.Context, link, grant, kind string, data map[string]any) {
	body, _ := json.Marshal(data)
	if _, err := b.db.ExecContext(ctx, `INSERT INTO bridge_event (link, grant_id, kind, data) VALUES ($1, $2, $3, $4)`,
		link, grant, kind, body); err != nil {
		log.Printf("link %s: event %s not queued: %v", link, kind, err)
		return
	}
	select {
	case b.wake <- struct{}{}:
	default:
	}
}

type event struct {
	ID    int64           `json:"id"`
	Link  string          `json:"link"`
	Grant string          `json:"grant"`
	Kind  string          `json:"kind"`
	Data  json.RawMessage `json:"data"`
	At    time.Time       `json:"at"`
}

// deliver sends queued events to Django in order until it answers 200; each delivered batch is deleted.
func (b *bridge) deliver(ctx context.Context) {
	backoff := time.Second
	lastSweep := time.Time{}
	limit, single := deliverEvents, 0
	for {
		if time.Since(lastSweep) > time.Hour {
			b.forgetSent(ctx)
			lastSweep = time.Now()
		}
		batch, err := b.pending(ctx, limit)
		if err == nil && len(batch) > 0 {
			started := time.Now()
			var body []byte
			batch, body = fit(batch)
			err = b.post(ctx, body)
			var refused *refusedError
			if errors.As(err, &refused) {
				// Django refused this body as such (too big, unreadable): never retried as it is, or nothing
				// behind it is ever delivered. Several: one at a time until those are through. One: dropped.
				if len(batch) > 1 {
					limit, single = 1, len(batch)
					log.Printf("op=deliver refused (%d) for %d events: one at a time", refused.status, len(batch))
					continue
				}
				// Only history, or a body Django says is too large, is ever dropped. A 400 on anything else is most
				// likely ours (a host or route misconfigured): pairings, codes and log-outs wait for it to be fixed.
				if batch[0].Kind != "history" && refused.status != http.StatusRequestEntityTooLarge {
					err = refused
				} else if _, err = b.db.ExecContext(ctx, `DELETE FROM bridge_event WHERE id = $1`, batch[0].ID); err == nil {
					log.Printf("op=deliver dropped 1 %s event (django %d)", batch[0].Kind, refused.status) // never its data
					if single--; single <= 0 {
						limit = deliverEvents
					}
					backoff = time.Second
					continue
				}
			}
			if err == nil {
				// Exactly the ids sent: one committed late with a lower id is still waiting, not deleted unseen.
				ids := make([]int64, len(batch))
				for i, e := range batch {
					ids[i] = e.ID
				}
				_, err = b.db.ExecContext(ctx, `DELETE FROM bridge_event WHERE id = ANY($1)`, pq.Array(ids))
				log.Printf("op=deliver events=%d ms=%d", len(batch), time.Since(started).Milliseconds())
				if single > 0 {
					if single -= len(batch); single <= 0 {
						limit = deliverEvents
					}
				}
				backoff = time.Second
				continue
			}
		}
		if err != nil {
			log.Printf("op=deliver failed: %v (again in %s)", err, backoff)
			if !wait(ctx, backoff) {
				return
			}
			if backoff < 60*time.Second {
				backoff *= 2
			}
			continue
		}
		select {
		case <-ctx.Done():
			return
		case <-b.wake:
		case <-time.After(30 * time.Second):
		}
	}
}

func wait(ctx context.Context, d time.Duration) bool {
	select {
	case <-ctx.Done():
		return false
	case <-time.After(d):
		return true
	}
}

// deliverBytes: one delivery stays well under what Django reads in one request (DATA_UPLOAD_MAX_MEMORY_SIZE,
// 2.5 MB): a history burst is sent in several.
const (
	deliverBytes  = 1 << 20
	deliverEvents = 50
)

func (b *bridge) pending(ctx context.Context, limit int) ([]event, error) {
	rows, err := b.db.QueryContext(ctx, `SELECT id, link, grant_id, kind, data, created_at FROM bridge_event
		ORDER BY id LIMIT $1`, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []event
	size := 0
	for rows.Next() {
		var e event
		var data []byte
		if err := rows.Scan(&e.ID, &e.Link, &e.Grant, &e.Kind, &data, &e.At); err != nil {
			return nil, err
		}
		if size += len(data); len(out) > 0 && size > deliverBytes {
			break // the rest goes in the next delivery
		}
		e.Data = data
		out = append(out, e)
	}
	return out, rows.Err()
}

// refusedError: Django answered that this body can never be taken (400 unreadable or too big, 413). Any other
// answer (404 when the token is wrong, 5xx) is tried again as it is: nothing is dropped for it.
type refusedError struct{ status int }

func (e *refusedError) Error() string { return fmt.Sprintf("django refused the body (%d)", e.status) }

// encode: the body as sent. Not HTML-escaped (<, > and & would take six bytes each); U+2028/9 and controls are
// still escaped by encoding/json, which is why the size is measured on these bytes, never on the stored rows.
func encode(batch []event) []byte {
	var out bytes.Buffer
	enc := json.NewEncoder(&out)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(map[string]any{"events": batch})
	return out.Bytes()
}

// fit: the first events whose body stays under deliverBytes (always at least one), and that body.
func fit(batch []event) ([]event, []byte) {
	body := encode(batch)
	for len(batch) > 1 && len(body) > deliverBytes {
		batch = batch[:len(batch)/2]
		body = encode(batch)
	}
	return batch, body
}

func (b *bridge) post(ctx context.Context, body []byte) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, b.callback, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+b.token)
	resp, err := b.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusBadRequest || resp.StatusCode == http.StatusRequestEntityTooLarge {
		return &refusedError{resp.StatusCode}
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("django answered %d", resp.StatusCode)
	}
	return nil
}

// incoming: a new one-to-one message, as Django gets it, or false: from someone to the person, or from the person
// to someone (written on her phone: it tells Django she already answered). Groups, status updates, channels, her
// chat with herself (Confío's note) and anything without text are never passed on.
func incoming(ctx context.Context, nameFn func(types.MessageInfo) string, evt *events.Message, own ...string) (map[string]any, bool) {
	info := evt.Info
	if info.IsGroup || evt.IsEdit || evt.IsViewOnce || info.Chat.Server == types.BroadcastServer ||
		(info.Chat.Server != types.DefaultUserServer && info.Chat.Server != types.HiddenUserServer) {
		return nil, false
	}
	// Her chat with herself (her notes, Confío's note): never, whether WhatsApp names it by her number or her LID.
	if info.IsFromMe && info.Chat.User == info.Sender.User {
		return nil, false
	}
	for _, user := range own {
		if user != "" && info.Chat.User == user {
			return nil, false
		}
	}
	// A NUL cannot be stored in the queue (jsonb): one would lose the whole event, a history batch with it.
	text := strings.ReplaceAll(textOf(evt.Message), "\x00", "")
	if strings.TrimSpace(text) == "" {
		return nil, false
	}
	name := strings.ReplaceAll(nameFn(info), "\x00", "")
	if looksPrivate(name + " " + text) {
		return nil, false // a login code or a password: never written anywhere, not even in this queue
	}
	if runes := []rune(text); len(runes) > 1000 {
		text = string(runes[:1000])
	}
	chat := chatOf(info, own...)
	phone := ""
	if chat.Server == types.DefaultUserServer {
		phone = chat.User // the other person's number, never hers
	}
	data := map[string]any{
		"chat": chat.String(), "name": name, "phone": phone, "text": text,
		"id": string(info.ID), "at": info.Timestamp.Unix(), "from_me": info.IsFromMe,
		"business": businessOf(info),
	}
	if lid := lidOf(info, own...); !lid.IsEmpty() {
		data["lid"] = lid.String() // Django matches either form, as it does a read's
	}
	return data, true
}

// chatOf: one chat, one id: the phone-number form when WhatsApp gives it (withNumber fills it from the store), so
// her messages and the contact's (which may be addressed by LID on one side) are the same conversation. Never her
// own number.
func chatOf(info types.MessageInfo, own ...string) types.JID {
	chat := info.Chat.ToNonAD()
	if alt := otherAlt(info); chat.Server == types.HiddenUserServer && alt.Server == types.DefaultUserServer &&
		alt.User != "" && !slices.Contains(own, alt.User) {
		return alt.ToNonAD()
	}
	return chat
}

// lidOf: the other person's LID, whichever side WhatsApp names it on (the chat, or alongside a number), or EmptyJID.
func lidOf(info types.MessageInfo, own ...string) types.JID {
	for _, jid := range []types.JID{info.Chat, otherAlt(info)} {
		if jid.Server == types.HiddenUserServer && jid.User != "" && !slices.Contains(own, jid.User) {
			return jid.ToNonAD()
		}
	}
	return types.EmptyJID
}

// otherAlt: the other person's number form, as WhatsApp sends it alongside a LID: the sender's on their message,
// the recipient's on hers (her own SenderAlt is her number, never the chat).
func otherAlt(info types.MessageInfo) types.JID {
	if info.IsFromMe {
		return info.RecipientAlt
	}
	return info.SenderAlt
}

// withNumber: a chat WhatsApp names by its LID with no number alongside gets the number the store knows for that
// LID, so the contact's messages and hers land in the same chat (Julian's link, 2026-12-11: a contact's messages
// under the LID, his replies under the number, every reply missed and "sigue esperando tu respuesta" pushed).
func withNumber(info *types.MessageInfo, number func(types.JID) types.JID) {
	if number == nil || info.Chat.Server != types.HiddenUserServer {
		return
	}
	if otherAlt(*info).Server == types.DefaultUserServer {
		return // WhatsApp gave it
	}
	pn := number(info.Chat.ToNonAD())
	if pn.Server != types.DefaultUserServer || pn.User == "" {
		return
	}
	info.RecipientAlt = pn.ToNonAD()
	if !info.IsFromMe {
		info.SenderAlt = pn.ToNonAD()
	}
}

// answeredOf: she answered a one-to-one chat on her phone with something incoming() does not pass on (a voice note,
// a sticker, a photo without words, a reaction, a code): only the chat and when, never what it was. Django settles
// "espera tu respuesta" with it.
func answeredOf(evt *events.Message, own ...string) (map[string]any, bool) {
	info := evt.Info
	m := evt.Message
	if !info.IsFromMe || info.IsGroup || evt.IsEdit || m == nil || info.Timestamp.IsZero() ||
		(info.Chat.Server != types.DefaultUserServer && info.Chat.Server != types.HiddenUserServer) {
		return nil, false
	}
	// Something she sent the person (a reaction taken back, a deletion or a key share is no answer).
	if m.GetReactionMessage().GetText() == "" && m.GetAudioMessage() == nil && m.GetStickerMessage() == nil &&
		m.GetImageMessage() == nil && m.GetVideoMessage() == nil && m.GetPtvMessage() == nil &&
		m.GetDocumentMessage() == nil && m.GetLocationMessage() == nil && m.GetContactMessage() == nil &&
		m.GetConversation() == "" && m.GetExtendedTextMessage().GetText() == "" {
		return nil, false
	}
	chat := chatOf(info, own...)
	if info.Chat.User == info.Sender.User || slices.Contains(own, info.Chat.User) || slices.Contains(own, chat.User) {
		return nil, false // her chat with herself
	}
	data := map[string]any{"chat": chat.String(), "at": info.Timestamp.Unix()}
	if lid := lidOf(info, own...); !lid.IsEmpty() {
		data["lid"] = lid.String()
	}
	return data, true
}

// readOf: the chat she read, by its number as incoming() names it (a LID resolved to its number), and when. Only a
// person's one-to-one chat, never her own chat; nothing when the number is unknown.
func readOf(chat, alt types.JID, at time.Time, number func(types.JID) types.JID, own ...string) (map[string]any, bool) {
	chat = chat.ToNonAD()
	data := map[string]any{"at": at.Unix()}
	if chat.Server == types.HiddenUserServer {
		// incoming() keeps a chat under its LID when its number is unknown: Django matches either.
		if slices.Contains(own, chat.User) {
			return nil, false
		}
		data["lid"] = chat.String()
		if alt.Server == types.DefaultUserServer {
			chat = alt.ToNonAD()
		} else {
			chat = number(chat).ToNonAD()
		}
		if chat.Server != types.DefaultUserServer || chat.User == "" {
			chat = types.EmptyJID
		}
	} else if chat.Server != types.DefaultUserServer || chat.User == "" {
		return nil, false
	}
	if at.IsZero() || (!chat.IsEmpty() && slices.Contains(own, chat.User)) {
		return nil, false
	}
	if !chat.IsEmpty() {
		data["chat"] = chat.String()
	}
	return data, true
}

// businessOf: how WhatsApp marks the sender, for Django. "api" when the messages are written by a provider or
// by Meta for the business (the Cloud API, a support bot like a bank's or a phone company's), "app" for any other
// verified business account (a shop on the WhatsApp Business app), "" for a person or her own message. Django
// keeps "espera tu respuesta" and follow-ups for people (BCP's and Entel Perú's bots, Carlos, 2026-12-03).
func businessOf(info types.MessageInfo) string {
	v := info.VerifiedName
	if info.IsFromMe || v == nil {
		return ""
	}
	if v.ActualActors != 0 || v.HostStorage == 2 {
		return "api"
	}
	return "app"
}

const (
	historyDays  = 30  // as Django keeps them (WHATSAPP_LINK_HISTORY_DAYS)
	historyMb    = 64  // what WhatsApp may send a new device, at most
	historyBatch = 100 // messages per queued event
)

type webParser func(types.JID, *waWeb.WebMessageInfo) (*events.Message, error)

// past: the one-to-one text messages of a history blob WhatsApp sent the new device, newer than historyDays and
// filtered exactly as incoming() filters a new message (groups, status, channels, her own chat, no text, codes:
// never). Django keeps them to be asked about; only one written after the link is looked at (and may be told),
// as a new message would have been.
func past(ctx context.Context, parse webParser, nameFn func(types.MessageInfo) string, lookup func(types.JID) types.JID,
	blob *waHistorySync.HistorySync, now time.Time, own ...string) []map[string]any {
	if blob == nil || blob.GetSyncType() == waHistorySync.HistorySync_PUSH_NAME {
		return nil
	}
	since := now.Add(-historyDays * 24 * time.Hour)
	var out []map[string]any
	for _, conv := range blob.GetConversations() {
		chat, err := types.ParseJID(conv.GetID())
		if err != nil || (chat.Server != types.DefaultUserServer && chat.Server != types.HiddenUserServer) {
			continue // groups, status, channels: never
		}
		// A chat WhatsApp names by its LID: its number, when the history gives it, keeps it the same chat as the
		// new messages (which carry the number).
		var number types.JID
		if pn, err := types.ParseJID(conv.GetPnJID()); err == nil && pn.Server == types.DefaultUserServer {
			number = pn.ToNonAD()
		}
		saved := conv.GetName()
		if saved == "" {
			saved = conv.GetDisplayName()
		}
		for _, item := range conv.GetMessages() {
			web := item.GetMessage()
			if web == nil || web.GetMessageTimestamp() == 0 || time.Unix(int64(web.GetMessageTimestamp()), 0).Before(since) {
				continue
			}
			evt, err := parse(chat, web)
			if err != nil || evt == nil {
				continue
			}
			// A history message carries the business mark on the web message itself (ParseWebMessage leaves it out):
			// the same mark a new message carries, so businessOf reads both alike.
			if evt.Info.VerifiedName == nil && web.GetVerifiedBizName() != "" {
				evt.Info.VerifiedName = &types.VerifiedName{ActualActors: int(web.GetBizPrivacyStatus())}
			}
			if chat.Server == types.HiddenUserServer && !number.IsEmpty() {
				evt.Info.RecipientAlt = number
				if !evt.Info.IsFromMe {
					evt.Info.SenderAlt = number
				}
			}
			withNumber(&evt.Info, lookup)
			named := func(info types.MessageInfo) string {
				if saved != "" {
					return saved // the chat as her phone names it: the contacts may not be synced yet
				}
				return nameFn(info)
			}
			if data, ok := incoming(ctx, named, evt, own...); ok {
				out = append(out, data)
			} else if data, ok := answeredOf(evt, own...); ok {
				data["answered"] = true // that she answered, never what: Django keeps only the time
				out = append(out, data)
			}
		}
	}
	return out
}

func textOf(m *waE2E.Message) string {
	if m == nil {
		return ""
	}
	switch {
	case m.GetConversation() != "":
		return m.GetConversation()
	case m.GetExtendedTextMessage().GetText() != "":
		return m.GetExtendedTextMessage().GetText()
	case m.GetImageMessage().GetCaption() != "":
		return "[foto] " + m.GetImageMessage().GetCaption()
	case m.GetVideoMessage().GetCaption() != "":
		return "[video] " + m.GetVideoMessage().GetCaption()
	case m.GetDocumentMessage().GetCaption() != "":
		return "[documento] " + m.GetDocumentMessage().GetCaption()
	}
	return ""
}

// nameOf: the chat's name as the person saved it, else the sender's own WhatsApp name, else the number.
func nameOf(ctx context.Context, client *whatsmeow.Client, info types.MessageInfo) string {
	contact := func(jid types.JID) (types.ContactInfo, bool) {
		found, err := client.Store.Contacts.GetContact(ctx, jid)
		return found, err == nil && found.Found
	}
	number := func(lid types.JID) types.JID {
		pn, err := client.Store.LIDs.GetPNForLID(ctx, lid)
		if err != nil {
			return types.EmptyJID
		}
		return pn
	}
	return nameFrom(contact, number, info)
}

// nameFrom: every id the chat goes by (its LID and its number) is asked for a saved name before any is asked for
// the sender's own WhatsApp name. WhatsApp keeps the person's saved names on the number and only the sender's own
// name on the LID, so asking the LID first named the chat as the sender calls himself, not as she saved him.
func nameFrom(contact func(types.JID) (types.ContactInfo, bool), number func(types.JID) types.JID,
	info types.MessageInfo) string {
	ids := []types.JID{info.Chat}
	if !info.IsFromMe {
		ids = append(ids, info.SenderAlt) // on her own message the sender is her
	}
	ids = append(ids, info.RecipientAlt)
	for _, jid := range append([]types.JID(nil), ids...) {
		if jid.Server == types.HiddenUserServer {
			ids = append(ids, number(jid.ToNonAD()))
		}
	}
	var found []types.ContactInfo
	seen := map[types.JID]bool{}
	for _, jid := range ids {
		if jid.IsEmpty() || seen[jid.ToNonAD()] {
			continue
		}
		seen[jid.ToNonAD()] = true
		if c, ok := contact(jid.ToNonAD()); ok {
			found = append(found, c)
		}
	}
	for _, c := range found {
		for _, name := range []string{c.FullName, c.FirstName, c.BusinessName} {
			if name != "" {
				return name
			}
		}
	}
	if !info.IsFromMe { // on her own message the push name is hers, not the chat's
		for _, c := range found {
			if c.PushName != "" {
				return c.PushName
			}
		}
		if info.PushName != "" {
			return info.PushName
		}
	}
	for _, jid := range ids {
		if jid.Server == types.DefaultUserServer {
			return "+" + jid.User
		}
	}
	return "Contacto"
}

// The same test as Django's service.private: a code, a password or a bank token. Kept in step with it.
var (
	securityWords = regexp.MustCompile(`(?i)c[oó]digo|\bcode\b|c[oó]d\.|\botp\b|\bpin\b|verifica|contrase|password|senha|` +
		`\bclave\b|\btoken\b|din[aá]mica|acceso|one[- ]time|single[- ]use|no lo compartas|no la compartas|no compartas|` +
		`never share|nunca compartas|autentica|2fa|seguridad|sign ?in|log ?in|iniciar sesi|ingres|confirma`)
	codeDigits = regexp.MustCompile(`\d{4,8}|[A-Z0-9]{6,8}`)
	spacing    = regexp.MustCompile(`[\s\p{Z}\-.]`) // \s is ASCII-only in Go: Unicode spaces too
)

func looksPrivate(text string) bool {
	return securityWords.MatchString(text) && codeDigits.MatchString(spacing.ReplaceAllString(text, ""))
}
