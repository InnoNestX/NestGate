// Package boost implements the OpenAI-compatible strategy proxy that fronts
// LM Studio, mirroring lib/boost.py in the Python/shell implementation.
//
// Models named "<base>@<strategy>" run a prompting strategy (cot, verify,
// sc<N>, think, think-<rest>) over one or more upstream completions; plain
// model names and all other paths are proxied raw. The Python plugin
// strategies (auto, math, code, check) are not ported yet and answer 501.
package boost

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

// DefaultStrategies mirrors BOOST_STRATEGIES' Python default.
var DefaultStrategies = []string{"auto", "math", "code", "check", "cot", "sc5", "think"}

// pluginStrategies exist only in the Python boost (lib/boost_plugins.py).
var pluginStrategies = map[string]bool{
	"auto": true, "math": true, "code": true, "check": true,
}

// Config holds boost settings. Zero values get the Python defaults.
type Config struct {
	ListenAddr string       // default 127.0.0.1:1235
	Upstream   string       // LMS_URL, default http://127.0.0.1:1234
	Strategies []string     // BOOST_STRATEGIES
	Parallel   int          // BOOST_PARALLEL, default 4
	Client     *http.Client // default: 900s timeout
}

// ConfigFromEnv reads BOOST_PORT (1235), LMS_URL, BOOST_STRATEGIES and
// BOOST_PARALLEL (4).
func ConfigFromEnv() (Config, error) {
	port := 1235
	if v := strings.TrimSpace(os.Getenv("BOOST_PORT")); v != "" {
		p, err := strconv.Atoi(v)
		if err != nil || p < 1 || p > 65535 {
			return Config{}, fmt.Errorf("boost: BOOST_PORT=%q is not a valid port", v)
		}
		port = p
	}
	cfg := Config{
		ListenAddr: net.JoinHostPort("127.0.0.1", strconv.Itoa(port)),
		Upstream:   os.Getenv("LMS_URL"),
	}
	if v := os.Getenv("BOOST_STRATEGIES"); strings.TrimSpace(v) != "" {
		for _, s := range strings.Split(v, ",") {
			if s = strings.TrimSpace(s); s != "" {
				cfg.Strategies = append(cfg.Strategies, s)
			}
		}
	}
	if v := strings.TrimSpace(os.Getenv("BOOST_PARALLEL")); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 {
			return Config{}, fmt.Errorf("boost: BOOST_PARALLEL=%q is not a positive integer", v)
		}
		cfg.Parallel = n
	}
	return cfg, nil
}

func (c *Config) applyDefaults() {
	if c.ListenAddr == "" {
		c.ListenAddr = "127.0.0.1:1235"
	}
	if c.Upstream == "" {
		c.Upstream = "http://127.0.0.1:1234"
	}
	c.Upstream = strings.TrimRight(c.Upstream, "/")
	if len(c.Strategies) == 0 {
		c.Strategies = append([]string(nil), DefaultStrategies...)
	}
	if c.Parallel < 1 {
		c.Parallel = 4
	}
	if c.Client == nil {
		c.Client = &http.Client{Timeout: 900 * time.Second}
	}
}

// Server builds the boost http.Server.
func Server(cfg Config) *http.Server {
	cfg.applyDefaults()
	return &http.Server{
		Addr:    cfg.ListenAddr,
		Handler: Handler(cfg),
		// No ReadTimeout/WriteTimeout: completions and streams are slow.
	}
}

// Run serves boost until the listener fails.
func Run(cfg Config) error {
	srv := Server(cfg)
	cfg.applyDefaults()
	fmt.Fprintf(os.Stderr, "boost: listening on %s -> %s (strategies: %s)\n",
		cfg.ListenAddr, cfg.Upstream, strings.Join(cfg.Strategies, ","))
	return srv.ListenAndServe()
}

type server struct {
	cfg Config
}

// Handler returns the boost http.Handler.
func Handler(cfg Config) http.Handler {
	cfg.applyDefaults()
	return &server{cfg: cfg}
}

func (s *server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch {
	case r.Method == http.MethodGet && r.URL.Path == "/health":
		writeJSON(w, http.StatusOK, map[string]any{
			"status":     true,
			"strategies": s.cfg.Strategies,
		})
	case r.Method == http.MethodGet && r.URL.Path == "/v1/models":
		s.handleModels(w, r)
	case r.Method == http.MethodPost && r.URL.Path == "/v1/chat/completions":
		s.handleChat(w, r)
	default:
		s.rawProxy(w, r, nil)
	}
}

// --- error helpers -------------------------------------------------------

// writeError writes {"error":{"message": msg}} with the given status.
func writeError(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]any{
		"error": map[string]any{"message": msg},
	})
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	body, err := json.Marshal(v)
	if err != nil {
		body = []byte(`{"error":{"message":"internal encode error"}}`)
		status = http.StatusInternalServerError
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(body)
}

// upstreamHTTPError is an upstream response with an error status; its body
// (first 500 chars) is relayed to the client under the same status.
type upstreamHTTPError struct {
	status int
	body   string
}

func (e *upstreamHTTPError) Error() string {
	return fmt.Sprintf("upstream HTTP %d: %s", e.status, e.body)
}

func first500(b []byte) string {
	s := string(b)
	if r := []rune(s); len(r) > 500 {
		return string(r[:500])
	}
	return s
}

// relayUpstreamError writes the client-facing error for a failed upstream
// call. unreachablePrefix distinguishes passthrough ("LM Studio not
// reachable") from strategy calls ("upstream error").
func relayUpstreamError(w http.ResponseWriter, err error, unreachablePrefix string) {
	if he, ok := err.(*upstreamHTTPError); ok {
		writeError(w, he.status, he.body)
		return
	}
	writeError(w, http.StatusBadGateway, unreachablePrefix+": "+err.Error())
}

// --- models --------------------------------------------------------------

func (s *server) handleModels(w http.ResponseWriter, r *http.Request) {
	resp, err := s.upstreamRequestCtx(r.Context(), http.MethodGet, "/v1/models", nil, nil)
	if err != nil {
		relayUpstreamError(w, err, "LM Studio not reachable")
		return
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		relayUpstreamError(w, err, "LM Studio not reachable")
		return
	}
	if resp.StatusCode >= 400 {
		writeError(w, resp.StatusCode, first500(body))
		return
	}
	var payload map[string]any
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	if err := dec.Decode(&payload); err != nil {
		writeError(w, http.StatusBadGateway, "LM Studio not reachable: invalid /v1/models response: "+err.Error())
		return
	}
	data, _ := payload["data"].([]any)
	out := make([]any, 0, len(data))
	out = append(out, data...)
	for _, entry := range data {
		m, ok := entry.(map[string]any)
		if !ok {
			continue
		}
		id, _ := m["id"].(string)
		if id == "" || strings.Contains(id, "embed") {
			continue
		}
		for _, strategy := range s.cfg.Strategies {
			virtual := make(map[string]any, len(m)+2)
			for k, v := range m {
				virtual[k] = v
			}
			virtual["id"] = id + "@" + strategy
			virtual["object"] = "model"
			virtual["owned_by"] = "nestgate-boost"
			out = append(out, virtual)
		}
	}
	payload["object"] = "list"
	payload["data"] = out
	writeJSON(w, http.StatusOK, payload)
}

// --- raw proxy / passthrough ---------------------------------------------

var hopHeaders = []string{
	"Connection", "Keep-Alive", "Proxy-Connection", "Te", "Trailer",
	"Upgrade", "X-Gateway-Secret",
}

func stripHopHeaders(h http.Header) {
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

// rawProxy forwards the request untouched (bodyOverride replaces the body
// when non-nil, used for chat passthrough where it was already read).
// Streaming responses are copied with a flush after every chunk. Upstream
// HTTP errors are relayed as {"error":{"message": <body first 500 chars>}}
// under the same status; unreachable upstreams answer 502.
func (s *server) rawProxy(w http.ResponseWriter, r *http.Request, bodyOverride []byte) {
	var body io.Reader
	if bodyOverride != nil {
		body = bytes.NewReader(bodyOverride)
	} else if r.Body != nil {
		body = r.Body
	}
	path := r.URL.RequestURI()
	resp, err := s.upstreamRequestCtx(r.Context(), r.Method, path, body, r.Header)
	if err != nil {
		writeError(w, http.StatusBadGateway, "LM Studio not reachable: "+err.Error())
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 400 {
		b, _ := io.ReadAll(resp.Body)
		writeError(w, resp.StatusCode, first500(b))
		return
	}
	dst := w.Header()
	for k, vs := range resp.Header {
		dst[k] = append([]string(nil), vs...)
	}
	stripHopHeaders(dst)
	w.WriteHeader(resp.StatusCode)
	flushCopy(w, resp.Body)
}

// flushCopy copies src to w, flushing after each chunk so SSE/streaming
// responses are never buffered.
func flushCopy(w http.ResponseWriter, src io.Reader) {
	flusher, _ := w.(http.Flusher)
	buf := make([]byte, 32<<10)
	for {
		n, err := src.Read(buf)
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				return
			}
			if flusher != nil {
				flusher.Flush()
			}
		}
		if err != nil {
			return
		}
	}
}

// upstreamURL joins the configured upstream base with a request path.
func (s *server) upstreamURL(path string) string {
	if strings.HasPrefix(path, "http://") || strings.HasPrefix(path, "https://") {
		return path
	}
	if !strings.HasPrefix(path, "/") {
		path = "/" + path
	}
	// Validate the base once; a malformed LMS_URL surfaces as a request error.
	if _, err := url.Parse(s.cfg.Upstream); err != nil {
		return s.cfg.Upstream + path
	}
	return s.cfg.Upstream + path
}
