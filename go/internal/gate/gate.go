// Package gate implements the loopback reverse proxy that fronts Open WebUI.
//
// Every request must carry the shared secret in the X-Gateway-Secret header;
// anything else is denied before it reaches the upstream. This mirrors
// lib/gate.py in the Python/shell implementation.
package gate

import (
	"bufio"
	"crypto/subtle"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"
)

// ErrSecretTooShort is returned when GATE_SECRET is missing or under 32 chars.
var ErrSecretTooShort = errors.New("webui-gate: GATE_SECRET missing or too short")

// MinSecretLen is the minimum accepted GATE_SECRET length.
const MinSecretLen = 32

// MaxHeaderBytes caps request headers at 64KiB; Go's http server answers
// 431 Request Header Fields Too Large beyond this.
const MaxHeaderBytes = 64 << 10

// hopHeaders are stripped in both directions, plus the gateway secret itself
// so it never leaks to the upstream.
var hopHeaders = []string{
	"Connection",
	"Keep-Alive",
	"Proxy-Connection",
	"Te",
	"Trailer",
	"Upgrade",
	"X-Gateway-Secret",
}

// Config holds gate settings. Zero values get the Python defaults.
type Config struct {
	Secret       string
	ListenAddr   string // default 127.0.0.1:8081
	UpstreamAddr string // host:port of Open WebUI, default 127.0.0.1:8080
}

// ConfigFromEnv reads GATE_SECRET, GATE_PORT (8081) and WEBUI_PORT (8080).
func ConfigFromEnv() (Config, error) {
	gatePort, err := envPort("GATE_PORT", 8081)
	if err != nil {
		return Config{}, err
	}
	webuiPort, err := envPort("WEBUI_PORT", 8080)
	if err != nil {
		return Config{}, err
	}
	return Config{
		Secret:       os.Getenv("GATE_SECRET"),
		ListenAddr:   net.JoinHostPort("127.0.0.1", strconv.Itoa(gatePort)),
		UpstreamAddr: net.JoinHostPort("127.0.0.1", strconv.Itoa(webuiPort)),
	}, nil
}

func envPort(name string, def int) (int, error) {
	v := strings.TrimSpace(os.Getenv(name))
	if v == "" {
		return def, nil
	}
	p, err := strconv.Atoi(v)
	if err != nil || p < 1 || p > 65535 {
		return 0, fmt.Errorf("webui-gate: %s=%q is not a valid port", name, v)
	}
	return p, nil
}

func (c *Config) applyDefaults() {
	if c.ListenAddr == "" {
		c.ListenAddr = "127.0.0.1:8081"
	}
	if c.UpstreamAddr == "" {
		c.UpstreamAddr = "127.0.0.1:8080"
	}
}

// ValidateSecret enforces the >=32 character rule.
func ValidateSecret(secret string) error {
	if len(secret) < MinSecretLen {
		return ErrSecretTooShort
	}
	return nil
}

// Handler returns the gate http.Handler. It returns ErrSecretTooShort if the
// configured secret is missing or too short.
func Handler(cfg Config) (http.Handler, error) {
	if err := ValidateSecret(cfg.Secret); err != nil {
		return nil, err
	}
	cfg.applyDefaults()
	g := &gate{secret: cfg.Secret, upstream: cfg.UpstreamAddr}

	target := &url.URL{Scheme: "http", Host: cfg.UpstreamAddr}
	g.proxy = &httputil.ReverseProxy{
		// FlushInterval -1 flushes after every write, so SSE / streaming
		// responses are never buffered.
		FlushInterval: -1,
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(target)
			stripHopHeaders(pr.Out.Header)
			// Preserve the original Host, as a loopback proxy should.
			pr.Out.Host = pr.In.Host
		},
		ModifyResponse: func(resp *http.Response) error {
			stripHopHeaders(resp.Header)
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			deny(w, http.StatusBadGateway)
		},
	}
	return g, nil
}

// Server builds the http.Server for the gate (header cap included).
func Server(cfg Config) (*http.Server, error) {
	h, err := Handler(cfg)
	if err != nil {
		return nil, err
	}
	cfg.applyDefaults()
	return &http.Server{
		Addr:           cfg.ListenAddr,
		Handler:        h,
		MaxHeaderBytes: MaxHeaderBytes,
		// No ReadTimeout/WriteTimeout: SSE streams are long-lived.
	}, nil
}

// Run serves the gate until the listener fails.
func Run(cfg Config) error {
	srv, err := Server(cfg)
	if err != nil {
		return err
	}
	cfg.applyDefaults()
	fmt.Fprintf(os.Stderr, "webui-gate: listening on %s -> %s\n", cfg.ListenAddr, cfg.UpstreamAddr)
	return srv.ListenAndServe()
}

type gate struct {
	secret   string
	upstream string
	proxy    *httputil.ReverseProxy
}

func (g *gate) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if !g.authorized(r) {
		deny(w, http.StatusForbidden)
		return
	}
	if isWebSocketUpgrade(r) {
		g.serveWebSocket(w, r)
		return
	}
	g.proxy.ServeHTTP(w, r)
}

func (g *gate) authorized(r *http.Request) bool {
	got := r.Header.Get("X-Gateway-Secret")
	if len(got) != len(g.secret) {
		// Still do a constant-time compare of equal-length inputs so the
		// timing does not obviously branch on length alone.
		_ = subtle.ConstantTimeCompare([]byte(g.secret), []byte(g.secret))
		return false
	}
	return subtle.ConstantTimeCompare([]byte(got), []byte(g.secret)) == 1
}

// deny writes the uniform deny shape: X-Gate: deny and body "Forbidden\n".
func deny(w http.ResponseWriter, status int) {
	h := w.Header()
	h.Set("X-Gate", "deny")
	h.Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(status)
	_, _ = io.WriteString(w, "Forbidden\n")
}

func stripHopHeaders(h http.Header) {
	// Headers named by the Connection header are hop-by-hop too.
	for _, conn := range h["Connection"] {
		for _, tok := range strings.Split(conn, ",") {
			if tok = strings.TrimSpace(tok); tok != "" {
				h.Del(tok)
			}
		}
	}
	for _, name := range hopHeaders {
		h.Del(name)
	}
}

func isWebSocketUpgrade(r *http.Request) bool {
	if !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
		return false
	}
	for _, tok := range strings.Split(r.Header.Get("Connection"), ",") {
		if strings.EqualFold(strings.TrimSpace(tok), "upgrade") {
			return true
		}
	}
	return false
}

// serveWebSocket pipes the raw connection to the upstream after the secret
// check, mirroring the Python gate. The handshake headers are forwarded with
// hop headers (and the secret) stripped, except the Upgrade/Connection pair
// the handshake itself needs.
func (g *gate) serveWebSocket(w http.ResponseWriter, r *http.Request) {
	hj, ok := w.(http.Hijacker)
	if !ok {
		deny(w, http.StatusBadGateway)
		return
	}
	upstream, err := net.DialTimeout("tcp", g.upstream, 10*time.Second)
	if err != nil {
		deny(w, http.StatusBadGateway)
		return
	}
	client, buf, err := hj.Hijack()
	if err != nil {
		_ = upstream.Close()
		return
	}
	defer client.Close()
	defer upstream.Close()

	if err := writeHandshake(upstream, r); err != nil {
		return
	}
	done := make(chan struct{}, 2)
	go func() {
		_, _ = io.Copy(upstream, buf) // buf may hold already-read client bytes
		done <- struct{}{}
	}()
	go func() {
		_, _ = io.Copy(client, upstream)
		done <- struct{}{}
	}()
	<-done
}

func writeHandshake(w io.Writer, r *http.Request) error {
	bw := bufio.NewWriter(w)
	uri := r.URL.RequestURI()
	if uri == "" {
		uri = "/"
	}
	if _, err := fmt.Fprintf(bw, "%s %s HTTP/1.1\r\n", r.Method, uri); err != nil {
		return err
	}
	host := r.Host
	if host == "" {
		host = r.URL.Host
	}
	if _, err := fmt.Fprintf(bw, "Host: %s\r\n", host); err != nil {
		return err
	}
	headers := r.Header.Clone()
	stripHopHeaders(headers)
	// Restore the upgrade pair the handshake requires.
	headers.Set("Connection", "Upgrade")
	headers.Set("Upgrade", "websocket")
	keys := make([]string, 0, len(headers))
	for k := range headers {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		for _, v := range headers[k] {
			if _, err := fmt.Fprintf(bw, "%s: %s\r\n", k, v); err != nil {
				return err
			}
		}
	}
	if _, err := io.WriteString(bw, "\r\n"); err != nil {
		return err
	}
	return bw.Flush()
}
