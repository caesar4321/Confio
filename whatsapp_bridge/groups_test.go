package main

import (
	"testing"
	"time"

	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	"google.golang.org/protobuf/proto"
)

func groupInfo(sender string) types.MessageInfo {
	info := person(sender)
	info.IsGroup = true
	info.Chat = types.NewJID("120363000000000001", types.GroupServer)
	info.Sender = types.NewJID(sender, types.DefaultUserServer)
	return info
}

func familia(types.JID) string { return "Familia" }

func TestGroupMessageCarriesTheGroupWhoWroteAndTheText(t *testing.T) {
	var asked types.MessageInfo
	author := func(info types.MessageInfo) string { asked = info; return "Tía Rosa" }
	data, ok := groupMessage(familia, author, message(groupInfo("59171234567"), "El asado es el sábado"), "59170000009")
	if !ok || data["chat"] != "120363000000000001@g.us" || data["name"] != "Familia" || data["group"] != true ||
		data["sender"] != "Tía Rosa" || data["text"] != "El asado es el sábado" || data["phone"] != "" ||
		data["from_me"] != false || data["to_me"] != false {
		t.Fatalf("group text: %v %v", ok, data)
	}
	// The author is named as a person: her saved name is looked up by the sender, never by the group.
	if asked.Chat.User != "59171234567" || asked.IsGroup {
		t.Fatalf("author asked by %v", asked.Chat)
	}
	mine := groupInfo("59170000009")
	mine.IsFromMe = true
	if data, ok := groupMessage(familia, author, message(mine, "yo llevo el carbón"), "59170000009"); !ok ||
		data["from_me"] != true || data["sender"] != "" || data["to_me"] != false {
		t.Fatalf("her own group message: %v %v", ok, data)
	}
	// Not a group's, without text, an edit, a view-once, or a code: never.
	if _, ok := groupMessage(familia, author, message(person("59171234567"), "hola"), ""); ok {
		t.Error("a one-to-one message passed as a group's")
	}
	if _, ok := groupMessage(familia, author, message(groupInfo("59171234567"), "  "), ""); ok {
		t.Error("an empty message passed")
	}
	if _, ok := groupMessage(familia, author, message(groupInfo("59171234567"), "Tu código de verificación es 482913"), ""); ok {
		t.Error("a code passed")
	}
	edit := message(groupInfo("59171234567"), "corregido")
	edit.IsEdit = true
	if _, ok := groupMessage(familia, author, edit, ""); ok {
		t.Error("an edit passed")
	}
	// A group named like a security notice is still a group: only the words of the message make a code.
	guard := func(types.JID) string { return "Seguridad vecinos" }
	if _, ok := groupMessage(guard, author, message(groupInfo("59171234567"), "Reunión a las 1900"), ""); !ok {
		t.Error("the group's name dropped its message")
	}
}

func TestGroupMessageSaidToHer(t *testing.T) {
	author := func(types.MessageInfo) string { return "Tía Rosa" }
	with := func(ctx *waE2E.ContextInfo) *events.Message {
		return &events.Message{Info: groupInfo("59171234567"), Message: &waE2E.Message{
			ExtendedTextMessage: &waE2E.ExtendedTextMessage{Text: proto.String("trae el carbón"), ContextInfo: ctx}}}
	}
	own := []string{"88888", "59170000009"} // her LID and her number
	cases := map[string]struct {
		ctx  *waE2E.ContextInfo
		want bool
	}{
		"mentioned by number": {&waE2E.ContextInfo{MentionedJID: []string{"59170000009@s.whatsapp.net"}}, true},
		"mentioned by lid":    {&waE2E.ContextInfo{MentionedJID: []string{"88888@lid"}}, true},
		"answers hers": {&waE2E.ContextInfo{Participant: proto.String("59170000009@s.whatsapp.net"),
			QuotedMessage: &waE2E.Message{Conversation: proto.String("¿qué llevo?")}}, true},
		"someone else mentioned": {&waE2E.ContextInfo{MentionedJID: []string{"59175555555@s.whatsapp.net"}}, false},
		"answers another": {&waE2E.ContextInfo{Participant: proto.String("59175555555@s.whatsapp.net"),
			QuotedMessage: &waE2E.Message{Conversation: proto.String("hola")}}, false},
		"nothing": {nil, false},
	}
	for name, c := range cases {
		data, ok := groupMessage(familia, author, with(c.ctx), own...)
		if !ok || data["to_me"] != c.want {
			t.Errorf("%s: to_me=%v ok=%v", name, data["to_me"], ok)
		}
	}
}

func TestGroupNamesAskOneUnknownGroupOnceAWhile(t *testing.T) {
	var names groupNames
	now := time.Unix(1800000000, 0)
	if !names.stale(now) {
		t.Fatal("an empty listing is not stale")
	}
	names.fill(map[string]string{"1@g.us": "Familia"}, now)
	if name, ok := names.get("1@g.us"); !ok || name != "Familia" || names.stale(now.Add(time.Hour)) {
		t.Fatal("the listing was not kept")
	}
	if !names.stale(now.Add(groupListEvery + time.Minute)) {
		t.Fatal("the listing never goes stale: a renamed group keeps its old name")
	}
	if !names.mayAsk("2@g.us", now) || names.mayAsk("2@g.us", now.Add(time.Minute)) || !names.mayAsk("2@g.us", now.Add(2*groupMissFor)) {
		t.Fatal("an unknown group is asked for once per groupMissFor")
	}
}
