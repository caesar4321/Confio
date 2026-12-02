package main

import (
	"fmt"
	"regexp"
	"strings"
	"time"

	waLog "go.mau.fi/whatsmeow/util/log"
)

// pairingLog: the client log of a device while it pairs. Like clientLog (WARN), plus the shape of the pairing
// stanzas WhatsApp sends (link code and passkey steps): tag and attribute names, with values and contents
// removed except a few protocol words. It tells why a pairing failed without logging a number or a key.
//
// It is also the only place the bridge hears WhatsApp ask for a new code (stage "refresh_code": whatsmeow has no
// event for it and only logs that it could not read the notification): `refresh` is called then.
type pairingLog struct {
	waLog.Logger
	recv    bool
	refresh func(asked time.Time)
}

func newPairingLog(refresh func(asked time.Time)) waLog.Logger {
	return pairingLog{Logger: clientLog(), refresh: refresh}
}

func (l pairingLog) Sub(module string) waLog.Logger {
	return pairingLog{Logger: l.Logger.Sub(module), recv: module == "Recv", refresh: l.refresh}
}

var (
	pairingStanza = regexp.MustCompile(`link_code_companion_reg|passkey`)
	attrValue     = regexp.MustCompile(`(\w+)="([^"]*)"`)
	nodeContent   = regexp.MustCompile(`>[^<]+<`)
	refreshStage  = regexp.MustCompile(`<link_code_companion_reg\b[^>]*\bstage="refresh_code"`)
	keptAttrs     = map[string]bool{"type": true, "stage": true, "xmlns": true, "should_show_push_notification": true}
)

func (l pairingLog) Debugf(msg string, args ...any) {
	if !l.recv {
		return
	}
	line := fmt.Sprintf(msg, args...)
	if !pairingStanza.MatchString(line) {
		return
	}
	if l.refresh != nil && refreshStage.MatchString(line) {
		// When it was asked is taken here, not when the goroutine gets to run: a code given in between is newer.
		asked := time.Now()
		go l.refresh(asked) // never on the socket's own reader: asking a code waits for an answer on it
	}
	line = attrValue.ReplaceAllStringFunc(line, func(attr string) string {
		parts := attrValue.FindStringSubmatch(attr)
		if keptAttrs[parts[1]] {
			return attr
		}
		return fmt.Sprintf(`%s="(%d)"`, parts[1], len(parts[2]))
	})
	line = nodeContent.ReplaceAllString(line, "><")
	if len(line) > 1500 {
		line = line[:1500]
	}
	l.Logger.Warnf("pairing stanza: %s", strings.Join(strings.Fields(line), " "))
}
