package gate

import (
	"bufio"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

const testSecret = "0123456789abcdef0123456789abcdef" // 32 chars

func upstreamAddr(t *testing.T, h http.Handler) string {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	return strings.TrimPrefix(srv.URL, "http://")
}

func newGate(t *testing.T, upstream string) *httptest.Server {
	t.Helper()
	h, err := Handler(Config{Secret: testSecret, UpstreamAddr: upstream})
	if err != nil {
		t.Fatalf("Handler: %v", err)
	}
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	return srv
}

func TestShortSecretRejected(t *testing.T) {
	for _, secret := range []string{"", "short", strings.Repeat("x", 31)} {
		if _, err := Handler(Config{Secret: secret}); err == nil {
			t.Errorf("secret len %d: want error", len(secret))
		} else if err.Error() != "webui-gate: GATE_SECRET missing or too short" {
			t.Errorf("secret len %d: error = %q", len(secret), err)
		}
		if err := ValidateSecret(secret); err == nil {
			t.Errorf("ValidateSecret len %d: want error", len(secret))
		}
	}
	if err := ValidateSecret(testSecret); err != nil {
		t.Errorf("ValidateSecret 32 chars: %v", err)
	}
}

func TestSecretOKAndDeny(t *testing.T) {
	upstream := upstreamAddr(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "hello upstream "+r.URL.Path)
	}))
	srv := newGate(t, upstream)

	// Correct secret is proxied.
	req, _ := http.NewRequest("GET", srv.URL+"/chat?q=1", nil)
	req.Header.Set("X-Gateway-Secret", testSecret)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || string(body) != "hello upstream /chat" {
		t.Errorf("ok: status %d body %q", resp.StatusCode, body)
	}

	// Missing and wrong secrets are denied with the deny shape.
	for _, secret := range []string{"", "wrong-secret-wrong-secret-wrong!", testSecret + "x"} {
		req, _ := http.NewRequest("GET", srv.URL+"/chat", nil)
		if secret != "" {
			req.Header.Set("X-Gateway-Secret", secret)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != http.StatusForbidden {
			t.Errorf("secret %q: status %d, want 403", secret, resp.StatusCode)
		}
		if string(body) != "Forbidden\n" {
			t.Errorf("secret %q: body %q", secret, body)
		}
		if resp.Header.Get("X-Gate") != "deny" {
			t.Errorf("secret %q: X-Gate = %q", secret, resp.Header.Get("X-Gate"))
		}
	}
}

func TestHeaderStripping(t *testing.T) {
	var got http.Header
	upstream := upstreamAddr(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Clone()
		w.Header().Set("Keep-Alive", "timeout=5")
		w.Header().Set("X-Upstream", "yes")
		fmt.Fprint(w, "ok")
	}))
	srv := newGate(t, upstream)

	req, _ := http.NewRequest("GET", srv.URL+"/", nil)
	req.Header.Set("X-Gateway-Secret", testSecret)
	req.Header.Set("Proxy-Connection", "keep-alive")
	req.Header.Set("Keep-Alive", "timeout=5")
	req.Header.Set("Te", "trailers")
	req.Header.Set("X-Custom", "keep-me")
	// Connection names X-Hop-Test as hop-by-hop; it must be stripped too.
	req.Header.Set("Connection", "X-Hop-Test")
	req.Header.Set("X-Hop-Test", "strip-me")

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	io.Copy(io.Discard, resp.Body)
	resp.Body.Close()

	for _, name := range []string{"X-Gateway-Secret", "Proxy-Connection", "Keep-Alive", "Te", "X-Hop-Test"} {
		if v := got.Get(name); v != "" {
			t.Errorf("upstream saw %s: %q, want stripped", name, v)
		}
	}
	if got.Get("X-Custom") != "keep-me" {
		t.Errorf("X-Custom = %q, want preserved", got.Get("X-Custom"))
	}
	if resp.Header.Get("Keep-Alive") != "" {
		t.Errorf("response Keep-Alive not stripped: %q", resp.Header.Get("Keep-Alive"))
	}
	if resp.Header.Get("X-Upstream") != "yes" {
		t.Errorf("X-Upstream missing")
	}
}

func TestUpstreamUnreachable502(t *testing.T) {
	// Reserve then release a port so nothing listens there.
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := ln.Addr().String()
	ln.Close()

	srv := newGate(t, addr)
	req, _ := http.NewRequest("GET", srv.URL+"/", nil)
	req.Header.Set("X-Gateway-Secret", testSecret)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != http.StatusBadGateway {
		t.Errorf("status %d, want 502", resp.StatusCode)
	}
	if string(body) != "Forbidden\n" || resp.Header.Get("X-Gate") != "deny" {
		t.Errorf("body %q X-Gate %q, want deny shape", body, resp.Header.Get("X-Gate"))
	}
}

func TestStreamingFlush(t *testing.T) {
	release := make(chan struct{})
	upstream := upstreamAddr(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: first\n\n")
		w.(http.Flusher).Flush()
		<-release
		fmt.Fprint(w, "data: second\n\n")
	}))
	srv := newGate(t, upstream)

	req, _ := http.NewRequest("GET", srv.URL+"/events", nil)
	req.Header.Set("X-Gateway-Secret", testSecret)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()

	// The first chunk must arrive before the upstream finishes.
	reader := bufio.NewReader(resp.Body)
	lineCh := make(chan string, 1)
	go func() {
		line, _ := reader.ReadString('\n')
		lineCh <- line
	}()
	select {
	case line := <-lineCh:
		if line != "data: first\n" {
			t.Errorf("first line %q", line)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("first SSE chunk was buffered by the gate")
	}
	close(release)
	rest, _ := io.ReadAll(reader)
	if !strings.Contains(string(rest), "data: second") {
		t.Errorf("rest %q", rest)
	}
}

func TestHeaderCap431(t *testing.T) {
	upstream := upstreamAddr(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "ok")
	}))
	srv, err := Server(Config{Secret: testSecret, ListenAddr: "127.0.0.1:0", UpstreamAddr: upstream})
	if err != nil {
		t.Fatal(err)
	}
	ln, err := net.Listen("tcp", srv.Addr)
	if err != nil {
		t.Fatal(err)
	}
	go srv.Serve(ln)
	defer srv.Close()

	conn, err := net.Dial("tcp", ln.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET / HTTP/1.1\r\nHost: x\r\nX-Gateway-Secret: %s\r\nX-Big: %s\r\n\r\n",
		testSecret, strings.Repeat("a", 70<<10))
	status, err := bufio.NewReader(conn).ReadString('\n')
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(status, "431") {
		t.Errorf("status line %q, want 431", status)
	}
}

func TestWebSocketPipe(t *testing.T) {
	// Fake upstream: echoes the handshake headers back as a 101, then
	// echoes raw bytes.
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		conn, err := ln.Accept()
		if err != nil {
			return
		}
		defer conn.Close()
		reader := bufio.NewReader(conn)
		var headers []string
		for {
			line, err := reader.ReadString('\n')
			if err != nil || line == "\r\n" {
				break
			}
			headers = append(headers, strings.TrimSpace(line))
		}
		fmt.Fprintf(conn, "HTTP/1.1 101 Switching Protocols\r\nX-Seen: %s\r\n\r\n",
			strings.Join(headers, " | "))
		io.Copy(conn, reader) // echo
	}()

	srv := newGate(t, ln.Addr().String())
	addr := strings.TrimPrefix(srv.URL, "http://")
	conn, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET /ws HTTP/1.1\r\nHost: %s\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"+
		"X-Gateway-Secret: %s\r\nSec-WebSocket-Key: abc\r\nSec-WebSocket-Version: 13\r\n\r\n",
		addr, testSecret)
	reader := bufio.NewReader(conn)
	var head strings.Builder
	for {
		line, err := reader.ReadString('\n')
		if err != nil {
			t.Fatal(err)
		}
		head.WriteString(line)
		if line == "\r\n" {
			break
		}
	}
	if !strings.Contains(head.String(), "101") {
		t.Fatalf("handshake response: %q", head.String())
	}
	if strings.Contains(head.String(), testSecret) {
		t.Errorf("secret leaked to upstream: %q", head.String())
	}
	if !strings.Contains(strings.ToLower(head.String()), "sec-websocket-key: abc") {
		t.Errorf("websocket headers not forwarded: %q", head.String())
	}
	fmt.Fprint(conn, "ping-payload")
	buf := make([]byte, len("ping-payload"))
	conn.SetReadDeadline(time.Now().Add(5 * time.Second))
	if _, err := io.ReadFull(reader, buf); err != nil {
		t.Fatal(err)
	}
	if string(buf) != "ping-payload" {
		t.Errorf("echo %q", buf)
	}
}

func TestWebSocketDenyWithoutSecret(t *testing.T) {
	upstream := upstreamAddr(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "should not reach")
	}))
	srv := newGate(t, upstream)
	req, _ := http.NewRequest("GET", srv.URL+"/ws", nil)
	req.Header.Set("Connection", "Upgrade")
	req.Header.Set("Upgrade", "websocket")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 403 || string(body) != "Forbidden\n" {
		t.Errorf("status %d body %q", resp.StatusCode, body)
	}
}
