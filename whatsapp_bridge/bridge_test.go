package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"runtime"
	"strings"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/proto/waAdv"
	"go.mau.fi/whatsmeow/proto/waCommon"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/proto/waHistorySync"
	"go.mau.fi/whatsmeow/proto/waWeb"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

func message(info types.MessageInfo, text string) *events.Message {
	return &events.Message{Info: info, Message: &waE2E.Message{Conversation: proto.String(text)}}
}

func person(user string) types.MessageInfo {
	jid := types.NewJID(user, types.DefaultUserServer)
	return types.MessageInfo{
		MessageSource: types.MessageSource{Chat: jid, Sender: jid},
		ID:            "ABC", Timestamp: time.Unix(1700000000, 0), PushName: "Farmacia",
	}
}

func named(types.MessageInfo) string { return "Farmacia Central" }

func TestIncomingPassesOnlyOneToOneTextFromOthers(t *testing.T) {
	ctx := context.Background()
	data, ok := incoming(ctx, named, message(person("59171234567"), "Su pedido está listo"), "")
	if !ok || data["name"] != "Farmacia Central" || data["phone"] != "59171234567" || data["text"] != "Su pedido está listo" ||
		data["chat"] != "59171234567@s.whatsapp.net" {
		t.Fatalf("one-to-one text: %v %v", ok, data)
	}

	mine := person("59171234567")
	mine.IsFromMe = true
	mine.Sender = types.NewJID("59170000009", types.DefaultUserServer) // her: the chat is the other person
	group := person("59171234567")
	group.IsGroup = true
	group.Chat = types.NewJID("1203630", types.GroupServer)
	status := person("59171234567")
	status.Chat = types.StatusBroadcastJID
	channel := person("59171234567")
	channel.Chat = types.NewJID("1203", types.NewsletterServer)
	// Her own message (written on her phone) is passed on, marked: it tells Django she already answered.
	if data, ok := incoming(ctx, named, message(mine, "ya voy"), ""); !ok || data["from_me"] != true {
		t.Fatalf("her own message: %v %v", ok, data)
	}
	// Her chat with herself (Confío's note lives there) never is, by her number or by her LID.
	if _, ok := incoming(ctx, named, message(mine, "nota"), "59171234567"); ok {
		t.Error("her chat with herself passed on")
	}
	self := mine
	self.Chat = types.NewJID("88888", types.HiddenUserServer)
	self.Sender = types.NewJID("88888", types.HiddenUserServer)
	if _, ok := incoming(ctx, named, message(self, "clave del banco"), "59171234567"); ok {
		t.Error("her chat with herself by LID passed on")
	}
	viewOnce := message(person("59171234567"), "solo una vez")
	viewOnce.IsViewOnce = true
	if _, ok := incoming(ctx, named, viewOnce, ""); ok {
		t.Error("a view-once message passed on")
	}
	for name, info := range map[string]types.MessageInfo{"group": group, "status": status, "channel": channel} {
		if _, ok := incoming(ctx, named, message(info, "hola"), ""); ok {
			t.Errorf("%s message passed on", name)
		}
	}
	if _, ok := incoming(ctx, named, &events.Message{Info: person("591"), Message: &waE2E.Message{}}, ""); ok {
		t.Error("a message without text passed on")
	}
	edit := message(person("59171234567"), "editado")
	edit.IsEdit = true
	if _, ok := incoming(ctx, named, edit, ""); ok {
		t.Error("an edit passed on as a new message")
	}
}

func TestIncomingLidChatKeepsThePhoneWhenKnown(t *testing.T) {
	info := person("59171234567")
	info.Chat = types.NewJID("123456789", types.HiddenUserServer)
	info.SenderAlt = types.NewJID("59171234567", types.DefaultUserServer)
	data, ok := incoming(context.Background(), named, message(info, "hola"), "")
	// One chat, one id: the phone-number form, so her messages and the contact's are the same conversation.
	if !ok || data["chat"] != "59171234567@s.whatsapp.net" || data["phone"] != "59171234567" {
		t.Fatalf("lid chat: %v", data)
	}
}

func TestIncomingCutsLongTextOnRunes(t *testing.T) {
	data, _ := incoming(context.Background(), named, message(person("591"), strings.Repeat("ñ", 1500)), "")
	if got := []rune(data["text"].(string)); len(got) != 1000 || string(got[999]) != "ñ" {
		t.Fatalf("cut to %d runes", len(got))
	}
}

func TestTextOfCaptions(t *testing.T) {
	m := &waE2E.Message{ImageMessage: &waE2E.ImageMessage{Caption: proto.String("comprobante")}}
	if textOf(m) != "[foto] comprobante" {
		t.Fatal(textOf(m))
	}
	if textOf(&waE2E.Message{AudioMessage: &waE2E.AudioMessage{}}) != "" {
		t.Fatal("an audio has no text to pass on")
	}
}

func TestMessageIDIsStableAndWhatsAppShaped(t *testing.T) {
	a, b := messageID("draft-1"), messageID("draft-1")
	if a != b || messageID("draft-2") == a || len(a) != 22 || !strings.HasPrefix(string(a), "3EB0") ||
		strings.ToUpper(string(a)) != string(a) {
		t.Fatalf("ids %s %s", a, b)
	}
}

func TestTypingForIsPacedAndBounded(t *testing.T) {
	if typingFor("hola") < time.Second || typingFor(strings.Repeat("a", 5000)) != 8*time.Second {
		t.Fatal("typing pace out of bounds")
	}
}

// parseWeb: what ParseWebMessage does for a one-to-one chat, without a client.
func parseWeb(chat types.JID, web *waWeb.WebMessageInfo) (*events.Message, error) {
	info := types.MessageInfo{
		MessageSource: types.MessageSource{Chat: chat, Sender: chat, IsFromMe: web.GetKey().GetFromMe(),
			IsGroup: chat.Server == types.GroupServer},
		ID: web.GetKey().GetID(), PushName: web.GetPushName(), Timestamp: time.Unix(int64(web.GetMessageTimestamp()), 0),
	}
	if info.IsFromMe {
		info.Sender = types.NewJID("59170000009", types.DefaultUserServer)
	}
	return &events.Message{Info: info, Message: web.GetMessage()}, nil
}

func webText(id string, at time.Time, fromMe bool, text string) *waHistorySync.HistorySyncMsg {
	return &waHistorySync.HistorySyncMsg{Message: &waWeb.WebMessageInfo{
		Key:              &waCommon.MessageKey{ID: proto.String(id), FromMe: proto.Bool(fromMe)},
		MessageTimestamp: proto.Uint64(uint64(at.Unix())),
		Message:          &waE2E.Message{Conversation: proto.String(text)},
	}}
}

func TestPastKeepsOnlyRecentOneToOneText(t *testing.T) {
	now := time.Unix(1800000000, 0)
	recent, old := now.Add(-2*24*time.Hour), now.Add(-31*24*time.Hour)
	blob := &waHistorySync.HistorySync{
		SyncType: waHistorySync.HistorySync_INITIAL_BOOTSTRAP.Enum(),
		Conversations: []*waHistorySync.Conversation{
			{ID: proto.String("59171234567@s.whatsapp.net"), Name: proto.String("Esposa Génesis"), Messages: []*waHistorySync.HistorySyncMsg{
				webText("A1", recent, false, "Compra pan"),
				webText("A2", recent, true, "ya voy"),
				webText("A3", old, false, "hace mucho"),
				webText("A4", recent, false, "Tu código de verificación es 482913"),
				webText("A5", recent, false, ""),
			}},
			{ID: proto.String("120363@g.us"), Messages: []*waHistorySync.HistorySyncMsg{webText("G1", recent, false, "grupo")}},
			{ID: proto.String("status@broadcast"), Messages: []*waHistorySync.HistorySyncMsg{webText("S1", recent, false, "estado")}},
			{ID: proto.String("59170000009@s.whatsapp.net"), Messages: []*waHistorySync.HistorySyncMsg{webText("N1", recent, true, "nota")}},
			{ID: proto.String("12345@lid"), PnJID: proto.String("59176543210@s.whatsapp.net"),
				Messages: []*waHistorySync.HistorySyncMsg{webText("L1", recent, false, "hola desde lid")}},
		},
	}
	rows := past(context.Background(), parseWeb, func(types.MessageInfo) string { return "+0" }, nil, blob, now, "59170000009")
	got := map[string]map[string]any{}
	for _, row := range rows {
		got[row["id"].(string)] = row
	}
	if len(rows) != 3 || got["A1"] == nil || got["A2"] == nil || got["L1"] == nil {
		t.Fatalf("kept %v", rows)
	}
	if got["A1"]["name"] != "Esposa Génesis" || got["A1"]["at"] != recent.Unix() || got["A2"]["from_me"] != true {
		t.Fatalf("row %v", got["A1"])
	}
	// The LID chat is the same chat as its new messages: by the number.
	if got["L1"]["chat"] != "59176543210@s.whatsapp.net" || got["L1"]["phone"] != "59176543210" {
		t.Fatalf("lid row %v", got["L1"])
	}
	push := &waHistorySync.HistorySync{SyncType: waHistorySync.HistorySync_PUSH_NAME.Enum(), Conversations: blob.Conversations}
	if len(past(context.Background(), parseWeb, func(types.MessageInfo) string { return "" }, nil, push, now)) != 0 {
		t.Fatal("a push-name blob is not messages")
	}
}

func TestBusinessSendersAreMarked(t *testing.T) {
	ctx := context.Background()
	shop, bot, hosted := person("51900000001"), person("51900000002"), person("51900000003")
	shop.VerifiedName = &types.VerifiedName{VerifiedLevel: "low"}
	bot.VerifiedName = &types.VerifiedName{VerifiedLevel: "high", ActualActors: 1}
	hosted.VerifiedName = &types.VerifiedName{HostStorage: 2}
	for want, info := range map[string]types.MessageInfo{"": person("51900000004"), "app": shop, "api": bot} {
		if data, ok := incoming(ctx, named, message(info, "hola"), ""); !ok || data["business"] != want {
			t.Fatalf("want %q: %v %v", want, ok, data)
		}
	}
	if data, _ := incoming(ctx, named, message(hosted, "hola"), ""); data["business"] != "api" {
		t.Fatalf("hosted by Meta: %v", data)
	}
	// Her own message is never marked, even when she is a business herself.
	mine := shop
	mine.IsFromMe = true
	mine.Sender = types.NewJID("59170000009", types.DefaultUserServer)
	if data, _ := incoming(ctx, named, message(mine, "ya voy"), ""); data["business"] != "" {
		t.Fatalf("her own message marked: %v", data)
	}

	now := time.Unix(1800000000, 0)
	recent := now.Add(-time.Hour)
	botMsg, shopMsg := webText("B1", recent, false, "Para continuar indícame tu DNI"), webText("C1", recent, false, "Su pedido")
	botMsg.GetMessage().VerifiedBizName = proto.String("BCP")
	botMsg.GetMessage().BizPrivacyStatus = waWeb.WebMessageInfo_BSP.Enum()
	shopMsg.GetMessage().VerifiedBizName = proto.String("Farmacia")
	blob := &waHistorySync.HistorySync{
		SyncType: waHistorySync.HistorySync_INITIAL_BOOTSTRAP.Enum(),
		Conversations: []*waHistorySync.Conversation{
			{ID: proto.String("51900000002@s.whatsapp.net"), Messages: []*waHistorySync.HistorySyncMsg{botMsg}},
			{ID: proto.String("51900000001@s.whatsapp.net"), Messages: []*waHistorySync.HistorySyncMsg{shopMsg}},
			{ID: proto.String("51900000004@s.whatsapp.net"), Messages: []*waHistorySync.HistorySyncMsg{
				webText("P1", recent, false, "hola")}},
		},
	}
	got := map[string]any{}
	for _, row := range past(ctx, parseWeb, named, nil, blob, now) {
		got[row["id"].(string)] = row["business"]
	}
	if got["B1"] != "api" || got["C1"] != "app" || got["P1"] != "" {
		t.Fatalf("history marks %v", got)
	}
}

// ---- with a database (BRIDGE_TEST_DSN, e.g. postgres://postgres@localhost/whatsapp_bridge_test?sslmode=disable)

func testDB(t *testing.T) *sql.DB {
	dsn := os.Getenv("BRIDGE_TEST_DSN")
	if dsn == "" {
		t.Skip("BRIDGE_TEST_DSN not set")
	}
	db, err := sql.Open("postgres", dsn)
	if err != nil {
		t.Fatal(err)
	}
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	for _, table := range []string{"bridge_link", "bridge_event", "bridge_sent"} {
		if _, err := db.Exec("DELETE FROM " + table); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() { db.Close() })
	return db
}

func TestSendIsAnsweredFromTheRowForAnIDAlreadyUsed(t *testing.T) {
	db := testDB(t)
	b := newBridge(db, nil, "token", "http://django")
	b.devices["7"] = &device{link: "7", grant: "g", paired: true} // no client: nothing may reach WhatsApp
	if _, err := db.Exec(`INSERT INTO bridge_sent (id, link, state, message_id) VALUES ('d1', '7', 'sent', '3EB0X')`); err != nil {
		t.Fatal(err)
	}
	if got := b.send(context.Background(), sendRequest{Link: "7", Grant: "g", ID: "d1", To: "591", Text: "hola"}); got.Status != "sent" ||
		got.MessageID != "3EB0X" {
		t.Fatalf("sent id: %+v", got)
	}
	// One that was on its way when the process died: never sent again.
	if _, err := db.Exec(`INSERT INTO bridge_sent (id, link, state) VALUES ('d2', '7', 'entering')`); err != nil {
		t.Fatal(err)
	}
	if got := b.send(context.Background(), sendRequest{Link: "7", Grant: "g", ID: "d2", To: "591", Text: "hola"}); got.Status != "unknown" {
		t.Fatalf("entering id: %+v", got)
	}
}

func TestSendRefusesAnotherPairingsWork(t *testing.T) {
	db := testDB(t)
	b := newBridge(db, nil, "token", "http://django")
	b.devices["7"] = &device{link: "7", grant: "new", paired: true}
	got := b.send(context.Background(), sendRequest{Link: "7", Grant: "old", ID: "d1", To: "591", Text: "hola"})
	if got.Status != "not_sent" || got.Error != "not_linked" {
		t.Fatalf("old grant: %+v", got)
	}
	var n int
	_ = db.QueryRow(`SELECT count(*) FROM bridge_sent`).Scan(&n)
	if n != 0 {
		t.Fatal("an id was claimed for a refused send")
	}
}

type fakeDjango struct {
	status int
	got    []map[string]any
	auth   string
}

func (f *fakeDjango) Do(r *http.Request) (*http.Response, error) {
	body, _ := io.ReadAll(r.Body)
	var payload map[string]any
	_ = json.Unmarshal(body, &payload)
	f.got = append(f.got, payload)
	f.auth = r.Header.Get("Authorization")
	return &http.Response{StatusCode: f.status, Body: io.NopCloser(strings.NewReader("{}"))}, nil
}

func TestEventsStayQueuedUntilDjangoTakesThem(t *testing.T) {
	db := testDB(t)
	b := newBridge(db, nil, "secret-token", "http://django/events")
	fake := &fakeDjango{status: http.StatusServiceUnavailable}
	b.http = fake
	ctx := context.Background()
	b.enqueue(ctx, "7", "g", "paired", map[string]any{"phone": "59171234567"})
	b.enqueue(ctx, "7", "g", "message", map[string]any{"text": "hola"})

	batch, _ := b.pending(ctx, 50)
	if err := b.post(ctx, encode(batch)); err == nil {
		t.Fatal("a 503 counted as delivered")
	}
	if left, _ := b.pending(ctx, 50); len(left) != 2 {
		t.Fatalf("events lost after a refusal: %d", len(left))
	}
	fake.status = http.StatusOK
	runCtx, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	go func() { b.deliver(runCtx); close(done) }()
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		if left, _ := b.pending(ctx, 50); len(left) == 0 {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	cancel()
	<-done
	if left, _ := b.pending(ctx, 50); len(left) != 0 {
		t.Fatal("delivered events not deleted")
	}
	last := fake.got[len(fake.got)-1]["events"].([]any)
	if len(last) != 2 || last[0].(map[string]any)["kind"] != "paired" || fake.auth != "Bearer secret-token" {
		t.Fatalf("delivered %v with %q", last, fake.auth)
	}
}

// sizedDjango: refuses a body over its limit (as Django's 2.5 MB) or one holding "poison"; records the rest.
type sizedDjango struct {
	limit     int
	largest   int
	delivered int
	refused   int
}

func (f *sizedDjango) Do(r *http.Request) (*http.Response, error) {
	body, _ := io.ReadAll(r.Body)
	var payload struct {
		Events []json.RawMessage `json:"events"`
	}
	status := http.StatusOK
	if len(body) > f.limit || strings.Contains(string(body), "poison") || json.Unmarshal(body, &payload) != nil {
		status = http.StatusBadRequest
		f.refused++
	} else {
		f.delivered += len(payload.Events)
		f.largest = max(f.largest, len(body))
	}
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader("{}"))}, nil
}

func runDeliver(t *testing.T, b *bridge, ctx context.Context) {
	runCtx, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	go func() { b.deliver(runCtx); close(done) }()
	deadline := time.Now().Add(10 * time.Second)
	for time.Now().Before(deadline) {
		if left, _ := b.pending(ctx, 50); len(left) == 0 {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	cancel()
	<-done
}

func TestOneDeliveryStaysUnderDjangosLimit(t *testing.T) {
	db := testDB(t)
	b := newBridge(db, nil, "token", "http://django")
	fake := &sizedDjango{limit: 2_500_000}
	b.http = fake
	ctx := context.Background()
	// "<>&" stored as 3 bytes; HTML-escaped it would be 18: what counts is the body as posted.
	text := strings.Repeat("<>&", 300)
	for i := 0; i < 40; i++ {
		rows := make([]any, 100)
		for j := range rows {
			rows[j] = map[string]any{"text": text, "id": fmt.Sprint(i, "-", j)}
		}
		b.enqueue(ctx, "7", "g", "history", map[string]any{"messages": rows})
	}
	runDeliver(t, b, ctx)
	if left, _ := b.pending(ctx, 50); len(left) != 0 || fake.refused != 0 || fake.delivered != 40 {
		t.Fatalf("left %d, refused %d, delivered %d", len(left), fake.refused, fake.delivered)
	}
	if fake.largest > deliverBytes+deliverBytes/2 || strings.Contains(string(encode([]event{{Data: json.RawMessage(`"<"`)}})), `\u003c`) {
		t.Fatalf("largest body %d", fake.largest)
	}
}

func TestARefusedEventNeverStallsTheQueue(t *testing.T) {
	db := testDB(t)
	b := newBridge(db, nil, "token", "http://django")
	fake := &sizedDjango{limit: 2_500_000}
	b.http = fake
	ctx := context.Background()
	for i := 0; i < 5; i++ {
		text := "hola"
		kind := "message"
		if i == 2 {
			text, kind = "poison", "history"
		}
		b.enqueue(ctx, "7", "g", kind, map[string]any{"text": text})
	}
	runDeliver(t, b, ctx)
	if left, _ := b.pending(ctx, 50); len(left) != 0 || fake.delivered != 4 {
		t.Fatalf("left %d, delivered %d", len(left), fake.delivered)
	}
	// A 400 on anything but history is most likely our own misconfiguration: the event waits, never dropped.
	b.enqueue(ctx, "7", "g", "paired", map[string]any{"text": "poison"})
	runCtx, cancel := context.WithTimeout(ctx, 1500*time.Millisecond)
	b.deliver(runCtx)
	cancel()
	if left, _ := b.pending(ctx, 50); len(left) != 1 || left[0].Kind != "paired" {
		t.Fatalf("a refused pairing event was dropped: %d left", len(left))
	}
	_, _ = b.db.ExecContext(ctx, `DELETE FROM bridge_event`)
	// Anything else Django answers (a wrong token's 404, a 5xx) keeps the events.
	b.enqueue(ctx, "7", "g", "message", map[string]any{"text": "hola"})
	b.http = &fakeDjango{status: http.StatusNotFound}
	batch, _ := b.pending(ctx, 50)
	var refused *refusedError
	if err := b.post(ctx, encode(batch)); err == nil || errors.As(err, &refused) {
		t.Fatalf("a 404 counted as refused or delivered: %v", err)
	}
}

func TestIncomingStripsNul(t *testing.T) {
	data, ok := incoming(context.Background(), func(types.MessageInfo) string { return "Ana\x00" },
		message(person("59171234567"), "ho\x00la"), "")
	if !ok || data["text"] != "hola" || data["name"] != "Ana" {
		t.Fatalf("%v %v", ok, data)
	}
}

func TestLogoutFindsTheKeysByTheFullDeviceID(t *testing.T) {
	db := testDB(t)
	ctx := context.Background()
	container := sqlstore.NewWithDB(db, "postgres", nil)
	if err := container.Upgrade(ctx); err != nil {
		t.Fatal(err)
	}
	dev := container.NewDevice()
	jid := types.NewADJID("59171234567", 0, 23) // as PairSuccess gives it: with its :device part
	dev.ID = &jid
	dev.Account = &waAdv.ADVSignedDeviceIdentity{Details: []byte{1}, AccountSignature: make([]byte, 64),
		AccountSignatureKey: make([]byte, 32), DeviceSignature: make([]byte, 64)}
	if err := container.PutDevice(ctx, dev); err != nil {
		t.Fatal(err)
	}
	b := newBridge(db, container, "token", "http://django")
	if _, err := db.Exec(`INSERT INTO bridge_link (link, grant_id, jid, state) VALUES ('7', 'g', $1, 'linked')`, jid.String()); err != nil {
		t.Fatal(err)
	}
	// A logout for an older pairing touches nothing.
	if err := b.logout("7", "older"); err != nil {
		t.Fatal(err)
	}
	if found, _ := container.GetDevice(ctx, jid); found == nil {
		t.Fatal("a stale logout deleted the current pairing's keys")
	}
	// Not in memory (after a restart): the keys are still found and deleted.
	if err := b.logout("7", "g"); err != nil {
		t.Fatal(err)
	}
	if found, _ := container.GetDevice(ctx, jid); found != nil {
		t.Fatal("keys left behind")
	}
	var rows int
	_ = db.QueryRow(`SELECT count(*) FROM bridge_link`).Scan(&rows)
	if rows != 0 {
		t.Fatal("link row left behind")
	}
}

func TestLooksPrivateMatchesDjango(t *testing.T) {
	if !looksPrivate("Banco Unión Tu código de verificación es 482913") {
		t.Fatal("a code passed")
	}
	if looksPrivate("Farmacia Su pedido está listo, son 120 Bs") {
		t.Fatal("an order was taken for a code")
	}
}

func TestProxiesPerCountryAreStickyPerLink(t *testing.T) {
	routes, err := parseProxies(`{"BO": "socks5://u-country-bo-session-{session}:p@gate.example:7000", "*": "socks5://u:p@any.example:8000"}`)
	if err != nil {
		t.Fatal(err)
	}
	bo := routes.For("bo", "7")
	if !strings.HasPrefix(bo, "socks5://u-country-bo-session-") || bo != routes.For("BO", "7") || bo == routes.For("BO", "8") {
		t.Fatalf("sticky per link: %s", bo)
	}
	if strings.Contains(bo, "{session}") || routes.For("MX", "7") != "socks5://u:p@any.example:8000" {
		t.Fatal("fallback or template")
	}
	none, _ := parseProxies("")
	if none.For("BO", "7") != "" {
		t.Fatal("no routes must mean direct")
	}
	lower, err := parseProxies(`{"bo": "socks5://u:p@x:1"}`)
	if err != nil || lower.Key("BO") != "BO" {
		t.Fatal("lowercase keys must match")
	}
	if _, err := parseProxies(`{"Bolivia": "socks5://u:p@x:1"}`); err == nil {
		t.Fatal("a key that is not a country accepted")
	}
	if _, err := parseProxies(`{"BO": "http://u:p@x:1"}`); err == nil {
		t.Fatal("a bad URL accepted")
	}
}

type captureLog struct{ lines *[]string }

func (c captureLog) Warnf(msg string, args ...any) {
	*c.lines = append(*c.lines, fmt.Sprintf(msg, args...))
}
func (c captureLog) Errorf(msg string, args ...any) {}
func (c captureLog) Infof(msg string, args ...any)  {}
func (c captureLog) Debugf(msg string, args ...any) {}
func (c captureLog) Sub(string) waLog.Logger        { return c }

func TestPairingLogKeepsTheShapeNotTheValues(t *testing.T) {
	var lines []string
	l := pairingLog{Logger: captureLog{&lines}}.Sub("Recv")
	l.Debugf("%s", `<notification from="s.whatsapp.net" type="link_code_companion_reg" id="123"><link_code_companion_reg stage="primary_hello" jid="59171234567@s.whatsapp.net"><link_code_pairing_ref>SECRETREF</link_code_pairing_ref></link_code_companion_reg></notification>`)
	l.Debugf("%s", `<message from="59171234567@s.whatsapp.net">hola</message>`)
	if len(lines) != 1 {
		t.Fatalf("lines: %v", lines)
	}
	got := lines[0]
	if strings.Contains(got, "59171234567") || strings.Contains(got, "SECRETREF") || !strings.Contains(got, `stage="primary_hello"`) ||
		!strings.Contains(got, "link_code_pairing_ref") {
		t.Fatalf("logged: %s", got)
	}
}

func TestPairingLogHearsWhatsAppAskForANewCode(t *testing.T) {
	var lines []string
	asked := make(chan struct{}, 4)
	l := pairingLog{Logger: captureLog{&lines}, refresh: func(time.Time) { asked <- struct{}{} }}.Sub("Recv")
	// The phone's own step, and other modules' lines, ask nothing.
	l.Debugf("%s", `<notification type="link_code_companion_reg"><link_code_companion_reg stage="primary_hello"><link_code_pairing_ref>R</link_code_pairing_ref></link_code_companion_reg></notification>`)
	l.Debugf("%s", `<message from="59171234567@s.whatsapp.net">stage="refresh_code"</message>`)
	pairingLog{Logger: captureLog{&lines}, refresh: func(time.Time) { asked <- struct{}{} }}.Sub("Send").Debugf("%s",
		`<link_code_companion_reg stage="refresh_code"></link_code_companion_reg>`)
	select {
	case <-asked:
		t.Fatal("asked for a code nobody asked for")
	case <-time.After(100 * time.Millisecond):
	}
	l.Debugf("%s", `<notification from="s.whatsapp.net" id="1" t="2" type="link_code_companion_reg"><link_code_companion_reg force_manual_refresh="false" stage="refresh_code"><link_code_pairing_ref>R</link_code_pairing_ref></link_code_companion_reg></notification>`)
	select {
	case <-asked:
	case <-time.After(2 * time.Second):
		t.Fatal("refresh_code was not heard")
	}
	// The time handed on is when the stanza came, not when the callback got to run: a code given in between
	// must count as newer.
	// One processor: the callback's goroutine cannot start before this one blocks on the channel below, so a
	// time taken inside it would be later than "returned".
	defer runtime.GOMAXPROCS(runtime.GOMAXPROCS(1))
	when := make(chan time.Time, 1)
	late := pairingLog{Logger: captureLog{&lines}, refresh: func(at time.Time) { when <- at }}.Sub("Recv")
	late.Debugf("%s", `<notification type="link_code_companion_reg"><link_code_companion_reg stage="refresh_code"></link_code_companion_reg></notification>`)
	returned := time.Now()
	if at := <-when; at.After(returned) {
		t.Fatalf("asked at %v, after the stanza was read at %v", at, returned)
	}
}

func TestMayRefreshOnlyTheWaitingPairingWithTimeLeft(t *testing.T) {
	now := time.Now()
	until, codeAt, asked := now.Add(5*time.Minute), now.Add(-time.Minute), now.Add(-time.Second)
	if !mayRefresh(true, false, until, codeAt, asked, now, 0) {
		t.Fatal("a waiting pairing asked by WhatsApp gets a new code")
	}
	for name, ok := range map[string]bool{
		"replaced or dropping":        mayRefresh(false, false, until, codeAt, asked, now, 0),
		"already paired":              mayRefresh(true, true, until, codeAt, asked, now, 0),
		"no time left to type it":     mayRefresh(true, false, now.Add(10*time.Second), codeAt, asked, now, 0),
		"past its count":              mayRefresh(true, false, until, codeAt, asked, now, maxRefreshes),
		"a newer code was just given": mayRefresh(true, false, until, now, asked, now, 0),
	} {
		if ok {
			t.Fatalf("%s: no new code", name)
		}
	}
}

func TestNameIsTheSavedOneEvenWhenTheChatIsALid(t *testing.T) {
	lid := types.NewJID("111", types.HiddenUserServer)
	pn := types.NewJID("5491100000000", types.DefaultUserServer)
	me := types.NewJID("5491199999999", types.DefaultUserServer)
	store := map[types.JID]types.ContactInfo{
		lid: {Found: true, PushName: "Su apodo"},
		pn:  {Found: true, FullName: "Carlos Trabajo", PushName: "Su apodo"},
		me:  {Found: true, FullName: "Yo"},
	}
	contact := func(jid types.JID) (types.ContactInfo, bool) { c, ok := store[jid]; return c, ok }
	toPN := func(jid types.JID) types.JID {
		if jid == lid {
			return pn
		}
		return types.EmptyJID
	}
	noPN := func(types.JID) types.JID { return types.EmptyJID }
	info := func(fromMe bool, senderAlt, recipientAlt types.JID) types.MessageInfo {
		return types.MessageInfo{MessageSource: types.MessageSource{Chat: lid, IsFromMe: fromMe, SenderAlt: senderAlt,
			RecipientAlt: recipientAlt}, PushName: "Su apodo"}
	}
	cases := []struct {
		name string
		info types.MessageInfo
		pn   func(types.JID) types.JID
		want string
	}{
		{"their message, number in SenderAlt", info(false, pn, types.EmptyJID), noPN, "Carlos Trabajo"},
		{"their message, number only from the LID map", info(false, types.EmptyJID, types.EmptyJID), toPN, "Carlos Trabajo"},
		{"her own message: never her own name", info(true, me, types.EmptyJID), toPN, "Carlos Trabajo"},
		{"no saved name anywhere: their own name", info(false, types.EmptyJID, types.EmptyJID), noPN, "Su apodo"},
	}
	for _, c := range cases {
		if got := nameFrom(contact, c.pn, c.info); got != c.want {
			t.Errorf("%s: got %q, want %q", c.name, got, c.want)
		}
	}
	// Her own message with nothing saved: the number, never her own push name.
	own := types.MessageInfo{MessageSource: types.MessageSource{Chat: pn, IsFromMe: true}, PushName: "Yo"}
	if got := nameFrom(func(types.JID) (types.ContactInfo, bool) { return types.ContactInfo{}, false }, noPN, own); got != "+5491100000000" {
		t.Errorf("own message, nothing saved: got %q", got)
	}
}

func TestReadOfNamesTheChatByItsNumber(t *testing.T) {
	at := time.Unix(1765100000, 0)
	pn := types.NewJID("59170000001", types.DefaultUserServer)
	lid := types.NewJID("123456789", types.HiddenUserServer)
	none := func(types.JID) types.JID { return types.EmptyJID }
	known := func(j types.JID) types.JID {
		if j == lid {
			return pn
		}
		return types.EmptyJID
	}
	want := pn.String()
	if data, ok := readOf(pn, types.EmptyJID, at, none); !ok || data["chat"] != want || data["at"] != at.Unix() {
		t.Fatalf("a number: %v %v", data, ok)
	}
	if data, ok := readOf(lid, pn, at, none); !ok || data["chat"] != want {
		t.Fatalf("a LID with its number alongside: %v %v", data, ok)
	}
	if data, ok := readOf(lid, types.EmptyJID, at, known); !ok || data["chat"] != want {
		t.Fatalf("a LID the store knows: %v %v", data, ok)
	}
	if data, ok := readOf(lid, types.EmptyJID, at, none); !ok || data["lid"] != lid.String() || data["chat"] != nil {
		t.Fatalf("a LID with no number goes by its LID, as incoming() keeps it: %v %v", data, ok)
	}
	if data, _ := readOf(lid, pn, at, none); data["lid"] != lid.String() {
		t.Fatalf("both forms: %v", data)
	}
	if _, ok := readOf(lid, types.EmptyJID, at, none, "123456789"); ok {
		t.Fatal("her own LID chat must not be sent")
	}
	if _, ok := readOf(types.NewJID("120363000000", types.GroupServer), types.EmptyJID, at, none); ok {
		t.Fatal("a group must not be sent")
	}
	if _, ok := readOf(pn, types.EmptyJID, at, none, "59170000001"); ok {
		t.Fatal("her own chat must not be sent")
	}
	if _, ok := readOf(pn, types.EmptyJID, time.Time{}, none); ok {
		t.Fatal("no time, nothing")
	}
}

func TestALidChatTakesTheNumberTheStoreKnows(t *testing.T) {
	pn := types.NewJID("59170000001", types.DefaultUserServer)
	lid := types.NewJID("123456789", types.HiddenUserServer)
	known := func(j types.JID) types.JID {
		if j == lid {
			return pn
		}
		return types.EmptyJID
	}
	theirs := types.MessageInfo{MessageSource: types.MessageSource{Chat: lid, Sender: lid}, ID: "A",
		Timestamp: time.Unix(1700000000, 0)}
	withNumber(&theirs, known)
	data, ok := incoming(context.Background(), named, message(theirs, "¿me confirmas?"), "59170000009")
	if !ok || data["chat"] != pn.String() || data["lid"] != lid.String() {
		t.Fatalf("the contact's message goes by the number: %v %v", data, ok)
	}
	mine := types.MessageInfo{MessageSource: types.MessageSource{Chat: lid, Sender: types.NewJID("987", types.HiddenUserServer),
		IsFromMe: true, SenderAlt: types.NewJID("59170000009", types.DefaultUserServer)}, ID: "B", Timestamp: time.Unix(1700000100, 0)}
	withNumber(&mine, known)
	if data, ok := incoming(context.Background(), named, message(mine, "sí"), "59170000009", "987"); !ok || data["chat"] != pn.String() {
		t.Fatalf("her answer is the same chat, never her own number: %v %v", data, ok)
	}
	unknown := types.MessageInfo{MessageSource: types.MessageSource{Chat: lid, Sender: lid}, ID: "C", Timestamp: time.Unix(1700000000, 0)}
	withNumber(&unknown, func(types.JID) types.JID { return types.EmptyJID })
	if data, _ := incoming(context.Background(), named, message(unknown, "hola"), ""); data["chat"] != lid.String() {
		t.Fatalf("no number known: the LID: %v", data)
	}
}

func TestAnsweredTellsOnlyTheChatOfHerAnswerWithoutWords(t *testing.T) {
	mine := person("59171234567")
	mine.IsFromMe = true
	mine.Sender = types.NewJID("59170000009", types.DefaultUserServer)
	voice := &events.Message{Info: mine, Message: &waE2E.Message{AudioMessage: &waE2E.AudioMessage{PTT: proto.Bool(true)}}}
	data, ok := answeredOf(voice, "59170000009")
	if !ok || data["chat"] != "59171234567@s.whatsapp.net" || data["at"] != mine.Timestamp.Unix() || len(data) != 2 {
		t.Fatalf("a voice note answers, with nothing of it: %v %v", data, ok)
	}
	byNumber := mine
	byNumber.RecipientAlt = types.NewJID("555", types.HiddenUserServer)
	if data, ok := answeredOf(&events.Message{Info: byNumber, Message: voice.Message}, "59170000009"); !ok ||
		data["lid"] != "555@lid" || data["chat"] != "59171234567@s.whatsapp.net" {
		t.Fatalf("a chat named by its number keeps the LID alongside: %v %v", data, ok)
	}
	if data, _ := incoming(context.Background(), named, message(byNumber, "sí"), "59170000009"); data["lid"] != "555@lid" {
		t.Fatalf("her text too: %v", data)
	}
	like := &events.Message{Info: mine, Message: &waE2E.Message{ReactionMessage: &waE2E.ReactionMessage{Text: proto.String("👍")}}}
	if _, ok := answeredOf(like, "59170000009"); !ok {
		t.Fatal("a reaction answers")
	}
	undone := &events.Message{Info: mine, Message: &waE2E.Message{ReactionMessage: &waE2E.ReactionMessage{Text: proto.String("")}}}
	deleted := &events.Message{Info: mine, Message: &waE2E.Message{ProtocolMessage: &waE2E.ProtocolMessage{}}}
	theirs := &events.Message{Info: person("59171234567"), Message: voice.Message}
	self := mine
	self.Chat = self.Sender
	group := mine
	group.IsGroup = true
	for name, evt := range map[string]*events.Message{
		"reaction taken back": undone, "deletion": deleted, "theirs": theirs,
		"her own chat":        {Info: self, Message: voice.Message},
		"group":               {Info: group, Message: voice.Message},
	} {
		if _, ok := answeredOf(evt, "59170000009"); ok {
			t.Fatalf("%s is no answer", name)
		}
	}
}
