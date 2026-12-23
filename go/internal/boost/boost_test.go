package boost

import (
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

// fakeUpstream records chat-completion request bodies and answers via fn.
type fakeUpstream struct {
	mu       sync.Mutex
	requests []map[string]any
	calls    atomic.Int32
	fn       func(call int, req map[string]any) (status int, text string, usage map[string]any)
	models   string
}

func (f *fakeUpstream) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/models":
			w.Header().Set("Content-Type", "application/json")
			if f.models != "" {
				fmt.Fprint(w, f.models)
			} else {
				fmt.Fprint(w, `{"object":"list","data":[`+
					`{"id":"gemma-3-27b","object":"model","owned_by":"lmstudio"},`+
					`{"id":"qwen3-32b","object":"model","owned_by":"lmstudio"},`+
					`{"id":"text-embedding-nomic","object":"model","owned_by":"lmstudio"}]}`)
			}
		case "/v1/chat/completions":
			var req map[string]any
			body, _ := io.ReadAll(r.Body)
			_ = json.Unmarshal(body, &req)
			f.mu.Lock()
			f.requests = append(f.requests, req)
			f.mu.Unlock()
			call := int(f.calls.Add(1)) - 1
			status, text, usage := f.fn(call, req)
			if status >= 400 {
				w.WriteHeader(status)
				fmt.Fprint(w, text)
				return
			}
			if usage == nil {
				usage = map[string]any{"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
			}
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"id": "chatcmpl-fake", "object": "chat.completion",
				"model": req["model"],
				"choices": []any{map[string]any{
					"index":         0,
					"message":       map[string]any{"role": "assistant", "content": text},
					"finish_reason": "stop",
				}},
				"usage": usage,
			})
		default:
			w.Header().Set("X-Upstream-Path", r.URL.Path)
			fmt.Fprintf(w, "raw:%s %s", r.Method, r.URL.RequestURI())
		}
	})
}

func (f *fakeUpstream) recorded() []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]map[string]any(nil), f.requests...)
}

func newBoost(t *testing.T, fake *fakeUpstream, cfg Config) *httptest.Server {
	t.Helper()
	upstream := httptest.NewServer(fake.handler())
	t.Cleanup(upstream.Close)
	cfg.Upstream = upstream.URL
	srv := httptest.NewServer(Handler(cfg))
	t.Cleanup(srv.Close)
	return srv
}

func postChat(t *testing.T, srv *httptest.Server, payload map[string]any) (int, map[string]any, string) {
	t.Helper()
	raw, _ := json.Marshal(payload)
	resp, err := http.Post(srv.URL+"/v1/chat/completions", "application/json", strings.NewReader(string(raw)))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	var decoded map[string]any
	_ = json.Unmarshal(body, &decoded)
	return resp.StatusCode, decoded, string(body)
}

func chatPayload(model string) map[string]any {
	return map[string]any{
		"model": model,
		"messages": []any{
			map[string]any{"role": "system", "content": "You are helpful."},
			map[string]any{"role": "user", "content": "What is 2+2?"},
		},
	}
}

func choiceText(t *testing.T, resp map[string]any) string {
	t.Helper()
	choices, _ := resp["choices"].([]any)
	if len(choices) != 1 {
		t.Fatalf("choices = %v", resp["choices"])
	}
	msg, _ := choices[0].(map[string]any)["message"].(map[string]any)
	text, _ := msg["content"].(string)
	return text
}

func messagesOf(req map[string]any) []map[string]any {
	raw, _ := req["messages"].([]any)
	out := make([]map[string]any, 0, len(raw))
	for _, m := range raw {
		out = append(out, m.(map[string]any))
	}
	return out
}

func TestHealth(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{})
	resp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var body map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&body)
	if body["status"] != true {
		t.Errorf("status = %v", body["status"])
	}
	strategies, _ := body["strategies"].([]any)
	if len(strategies) != len(DefaultStrategies) {
		t.Errorf("strategies = %v", strategies)
	}
}

func TestModelsVirtualListing(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{Strategies: []string{"cot", "sc5"}})
	resp, err := http.Get(srv.URL + "/v1/models")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var body map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&body)
	data, _ := body["data"].([]any)
	ids := map[string]map[string]any{}
	for _, entry := range data {
		m := entry.(map[string]any)
		ids[m["id"].(string)] = m
	}
	// 3 upstream + 2 non-embed models x 2 strategies.
	if len(data) != 7 {
		t.Fatalf("len(data) = %d, ids %v", len(data), ids)
	}
	for _, id := range []string{"gemma-3-27b@cot", "gemma-3-27b@sc5", "qwen3-32b@cot", "qwen3-32b@sc5"} {
		m, ok := ids[id]
		if !ok {
			t.Errorf("missing virtual model %s", id)
			continue
		}
		if m["owned_by"] != "nestgate-boost" {
			t.Errorf("%s owned_by = %v", id, m["owned_by"])
		}
	}
	for id := range ids {
		if strings.Contains(id, "embed") && strings.Contains(id, "@") {
			t.Errorf("embedding model got virtual variants: %s", id)
		}
	}
	if ids["gemma-3-27b"]["owned_by"] != "lmstudio" {
		t.Errorf("upstream entry mutated: %v", ids["gemma-3-27b"])
	}
}

func TestPassthrough(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "raw answer", nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := chatPayload("qwen3-32b")
	payload["temperature"] = 0.3
	status, resp, _ := postChat(t, srv, payload)
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	if choiceText(t, resp) != "raw answer" {
		t.Errorf("text = %q", choiceText(t, resp))
	}
	if _, hasBoost := resp["boost"]; hasBoost {
		t.Errorf("passthrough response gained boost field: %v", resp)
	}
	reqs := fake.recorded()
	if len(reqs) != 1 || reqs[0]["model"] != "qwen3-32b" {
		t.Fatalf("upstream requests = %v", reqs)
	}
	// Messages untouched (no COT system appended).
	msgs := messagesOf(reqs[0])
	if msgs[0]["content"] != "You are helpful." {
		t.Errorf("system mutated: %v", msgs[0])
	}
}

func TestOtherPathRawProxy(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{})
	resp, err := http.Get(srv.URL + "/v1/embeddings?x=1")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if string(body) != "raw:GET /v1/embeddings?x=1" {
		t.Errorf("body %q", body)
	}
}

func TestCot(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "step by step...\nFinal answer: 4", nil
	}}
	srv := newBoost(t, fake, Config{})
	status, resp, _ := postChat(t, srv, chatPayload("qwen3-32b@cot"))
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	if resp["model"] != "qwen3-32b@cot" || resp["object"] != "chat.completion" {
		t.Errorf("model/object = %v/%v", resp["model"], resp["object"])
	}
	if !strings.HasPrefix(resp["id"].(string), "boost-") {
		t.Errorf("id = %v", resp["id"])
	}
	boostField, _ := resp["boost"].(map[string]any)
	if boostField["strategy"] != "cot" {
		t.Errorf("boost = %v", boostField)
	}
	if _, ok := boostField["secs"].(float64); !ok {
		t.Errorf("boost.secs = %v", boostField["secs"])
	}
	usage, _ := resp["usage"].(map[string]any)
	if usage["total_tokens"] != float64(15) {
		t.Errorf("usage = %v", usage)
	}
	reqs := fake.recorded()
	if len(reqs) != 1 || reqs[0]["model"] != "qwen3-32b" || reqs[0]["stream"] != false {
		t.Fatalf("upstream request = %v", reqs)
	}
	msgs := messagesOf(reqs[0])
	wantSystem := "You are helpful.\n\n" + COTSystem
	if msgs[0]["content"] != wantSystem {
		t.Errorf("system = %q, want %q", msgs[0]["content"], wantSystem)
	}
}

func TestCotInsertsSystem(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "ok", nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := map[string]any{
		"model":    "m@cot",
		"messages": []any{map[string]any{"role": "user", "content": "hi"}},
	}
	if status, _, _ := postChat(t, srv, payload); status != 200 {
		t.Fatalf("status %d", status)
	}
	msgs := messagesOf(fake.recorded()[0])
	if len(msgs) != 2 || msgs[0]["role"] != "system" || msgs[0]["content"] != COTSystem {
		t.Errorf("messages = %v", msgs)
	}
}

func TestVerify(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		if call == 0 {
			return 200, "<think>secret reasoning</think>Draft: 5\nFinal answer: 5",
				map[string]any{"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
		}
		return 200, "Corrected.\nFinal answer: 4",
			map[string]any{"prompt_tokens": 20, "completion_tokens": 7, "total_tokens": 27}
	}}
	srv := newBoost(t, fake, Config{})
	status, resp, _ := postChat(t, srv, chatPayload("qwen3-32b@verify"))
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	if !strings.Contains(choiceText(t, resp), "Final answer: 4") {
		t.Errorf("text = %q", choiceText(t, resp))
	}
	usage, _ := resp["usage"].(map[string]any)
	if usage["total_tokens"] != float64(42) || usage["prompt_tokens"] != float64(30) {
		t.Errorf("usage not summed: %v", usage)
	}
	reqs := fake.recorded()
	if len(reqs) != 2 {
		t.Fatalf("calls = %d", len(reqs))
	}
	// Second call: original messages + verify prompt with the visible draft.
	msgs := messagesOf(reqs[1])
	last := msgs[len(msgs)-1]
	if last["role"] != "user" {
		t.Fatalf("last message = %v", last)
	}
	content := last["content"].(string)
	if !strings.Contains(content, "<draft>\nDraft: 5") {
		t.Errorf("verify prompt missing visible draft: %q", content)
	}
	if strings.Contains(content, "secret reasoning") {
		t.Errorf("verify prompt leaked think block: %q", content)
	}
	if msgs[0]["content"] != "You are helpful." {
		t.Errorf("verify call should use original system, got %q", msgs[0]["content"])
	}
}

func TestSCVote(t *testing.T) {
	answers := []string{
		"reasoning one\nFinal answer: B",
		"reasoning two\nFinal answer: (B)",
		"reasoning three\nFinal answer: A",
	}
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, answers[call%len(answers)], nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := chatPayload("qwen3-32b@sc3")
	payload["temperature"] = 0 // null/0 -> 0.7
	status, resp, _ := postChat(t, srv, payload)
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	if !strings.Contains(choiceText(t, resp), "Final answer: B") &&
		!strings.Contains(choiceText(t, resp), "Final answer: (B)") {
		t.Errorf("winner = %q, want a B answer", choiceText(t, resp))
	}
	reqs := fake.recorded()
	if len(reqs) != 3 {
		t.Fatalf("calls = %d, want 3 (no pick call)", len(reqs))
	}
	for _, req := range reqs {
		if req["temperature"] != 0.7 {
			t.Errorf("temperature = %v, want 0.7", req["temperature"])
		}
		msgs := messagesOf(req)
		if !strings.Contains(msgs[0]["content"].(string), COTSystem) {
			t.Errorf("sc run missing COT system: %v", msgs[0])
		}
	}
	usage, _ := resp["usage"].(map[string]any)
	if usage["total_tokens"] != float64(45) {
		t.Errorf("usage = %v, want summed 45", usage)
	}
}

func TestSCPickFallback(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		msgs := messagesOf(req)
		last := msgs[len(msgs)-1]["content"].(string)
		if strings.Contains(last, "Several independent answers") {
			return 200, "picked best\nFinal answer: 4", nil
		}
		return 200, fmt.Sprintf("free-form response %d with no final line", call), nil
	}}
	srv := newBoost(t, fake, Config{})
	status, resp, _ := postChat(t, srv, chatPayload("qwen3-32b@sc2"))
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	if !strings.Contains(choiceText(t, resp), "picked best") {
		t.Errorf("text = %q", choiceText(t, resp))
	}
	reqs := fake.recorded()
	if len(reqs) != 3 {
		t.Fatalf("calls = %d, want 2 samples + 1 pick", len(reqs))
	}
	// The pick request lists both visible answers.
	var pickContent string
	for _, req := range reqs {
		msgs := messagesOf(req)
		content := msgs[len(msgs)-1]["content"].(string)
		if strings.Contains(content, "Several independent answers") {
			pickContent = content
		}
	}
	if pickContent == "" {
		t.Fatal("no pick request recorded")
	}
	for _, want := range []string{"<answer 1>", "</answer 1>", "<answer 2>", "</answer 2>", "free-form response"} {
		if !strings.Contains(pickContent, want) {
			t.Errorf("pick prompt missing %q:\n%s", want, pickContent)
		}
	}
	usage, _ := resp["usage"].(map[string]any)
	if usage["total_tokens"] != float64(45) {
		t.Errorf("usage = %v, want summed over samples+pick", usage)
	}
}

func TestThinkGemma(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "ok", nil
	}}
	srv := newBoost(t, fake, Config{})

	// With an existing system message: prefix it.
	if status, _, _ := postChat(t, srv, chatPayload("gemma-3-27b@think")); status != 200 {
		t.Fatalf("status %d", status)
	}
	msgs := messagesOf(fake.recorded()[0])
	if msgs[0]["content"] != "<|think|>\nYou are helpful." {
		t.Errorf("system = %q", msgs[0]["content"])
	}

	// Without one: insert system "<|think|>".
	payload := map[string]any{
		"model":    "gemma-3-27b@think",
		"messages": []any{map[string]any{"role": "user", "content": "hi"}},
	}
	if status, _, _ := postChat(t, srv, payload); status != 200 {
		t.Fatalf("status %d", status)
	}
	msgs = messagesOf(fake.recorded()[1])
	if len(msgs) != 2 || msgs[0]["role"] != "system" || msgs[0]["content"] != "<|think|>" {
		t.Errorf("messages = %v", msgs)
	}
}

func TestThinkQwen(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "ok", nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := map[string]any{
		"model": "qwen3-32b@think",
		"messages": []any{
			map[string]any{"role": "user", "content": "first"},
			map[string]any{"role": "assistant", "content": "reply"},
			map[string]any{"role": "user", "content": "second"},
		},
	}
	if status, _, _ := postChat(t, srv, payload); status != 200 {
		t.Fatalf("status %d", status)
	}
	msgs := messagesOf(fake.recorded()[0])
	if msgs[0]["content"] != "first" {
		t.Errorf("first user mutated: %q", msgs[0]["content"])
	}
	if msgs[2]["content"] != "second /think" {
		t.Errorf("last user = %q, want 'second /think'", msgs[2]["content"])
	}
}

func TestThinkFallbackToCot(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "ok", nil
	}}
	srv := newBoost(t, fake, Config{})
	if status, _, _ := postChat(t, srv, chatPayload("llama-3.1-8b@think")); status != 200 {
		t.Fatalf("status %d", status)
	}
	msgs := messagesOf(fake.recorded()[0])
	if msgs[0]["content"] != "You are helpful.\n\n"+COTSystem {
		t.Errorf("fallback system = %q, want COT appended", msgs[0]["content"])
	}
}

func TestThinkRestRaisesMaxTokens(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, "ok\nFinal answer: 4", nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := chatPayload("gemma-3-27b@think-cot")
	payload["max_tokens"] = 100
	status, resp, _ := postChat(t, srv, payload)
	if status != 200 {
		t.Fatalf("status %d resp %v", status, resp)
	}
	req := fake.recorded()[0]
	if req["max_tokens"] != float64(4096) {
		t.Errorf("max_tokens = %v, want raised to 4096", req["max_tokens"])
	}
	msgs := messagesOf(req)
	if !strings.HasPrefix(msgs[0]["content"].(string), "<|think|>\n") ||
		!strings.Contains(msgs[0]["content"].(string), COTSystem) {
		t.Errorf("system = %q, want think prefix + COT", msgs[0]["content"])
	}
}

func TestUnknownStrategy400(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{})
	for _, model := range []string{"m@bogus", "m@sc1", "m@scx", "m@think-bogus"} {
		status, resp, _ := postChat(t, srv, chatPayload(model))
		if status != 400 {
			t.Errorf("%s: status %d, want 400", model, status)
		}
		msg := resp["error"].(map[string]any)["message"].(string)
		strategy := strings.SplitN(model, "@", 2)[1]
		if msg != "unknown strategy "+strategy {
			t.Errorf("%s: message %q", model, msg)
		}
	}
}

func TestPluginStrategy501(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{})
	for _, strategy := range []string{"auto", "math", "code", "check"} {
		status, resp, _ := postChat(t, srv, chatPayload("m@"+strategy))
		if status != 501 {
			t.Errorf("%s: status %d, want 501", strategy, status)
		}
		msg := resp["error"].(map[string]any)["message"].(string)
		want := fmt.Sprintf("strategy %s is not yet ported to the Go core; use the Python boost for it", strategy)
		if msg != want {
			t.Errorf("%s: message %q, want %q", strategy, msg, want)
		}
	}
}

func TestInvalidJSON400(t *testing.T) {
	srv := newBoost(t, &fakeUpstream{}, Config{})
	resp, err := http.Post(srv.URL+"/v1/chat/completions", "application/json", strings.NewReader("{not json"))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 400 {
		t.Errorf("status %d, want 400", resp.StatusCode)
	}
}

func TestStreamSSEShape(t *testing.T) {
	long := strings.Repeat("x", 900) + "\nFinal answer: 4"
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 200, long, nil
	}}
	srv := newBoost(t, fake, Config{})
	payload := chatPayload("qwen3-32b@cot")
	payload["stream"] = true
	raw, _ := json.Marshal(payload)
	resp, err := http.Post(srv.URL+"/v1/chat/completions", "application/json", strings.NewReader(string(raw)))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if ct := resp.Header.Get("Content-Type"); ct != "text/event-stream" {
		t.Errorf("Content-Type = %q", ct)
	}
	body, _ := io.ReadAll(resp.Body)
	lines := strings.Split(strings.TrimSpace(string(body)), "\n\n")
	if lines[len(lines)-1] != "data: [DONE]" {
		t.Fatalf("last event = %q", lines[len(lines)-1])
	}
	var assembled strings.Builder
	contentChunks := 0
	for i, line := range lines[:len(lines)-1] {
		if !strings.HasPrefix(line, "data: ") {
			t.Fatalf("event %d not SSE data: %q", i, line)
		}
		var chunk map[string]any
		if err := json.Unmarshal([]byte(strings.TrimPrefix(line, "data: ")), &chunk); err != nil {
			t.Fatalf("event %d invalid JSON: %v", i, err)
		}
		if chunk["object"] != "chat.completion.chunk" || chunk["model"] != "qwen3-32b@cot" {
			t.Errorf("chunk %d object/model = %v/%v", i, chunk["object"], chunk["model"])
		}
		choice := chunk["choices"].([]any)[0].(map[string]any)
		delta := choice["delta"].(map[string]any)
		if content, ok := delta["content"].(string); ok {
			contentChunks++
			if len([]rune(content)) > 400 {
				t.Errorf("chunk %d has %d chars, want <=400", i, len([]rune(content)))
			}
			assembled.WriteString(content)
			if choice["finish_reason"] != nil {
				t.Errorf("content chunk %d finish_reason = %v", i, choice["finish_reason"])
			}
		} else {
			// Final chunk.
			if i != len(lines)-2 || choice["finish_reason"] != "stop" {
				t.Errorf("finish chunk misplaced: i=%d finish=%v", i, choice["finish_reason"])
			}
		}
	}
	if assembled.String() != long {
		t.Errorf("assembled %d chars, want %d", len(assembled.String()), len(long))
	}
	if contentChunks != 3 { // ceil(917/400)
		t.Errorf("contentChunks = %d, want 3", contentChunks)
	}
	// Upstream call must be non-streaming.
	if fake.recorded()[0]["stream"] != false {
		t.Errorf("upstream stream = %v, want false", fake.recorded()[0]["stream"])
	}
}

func TestUpstreamHTTPErrorRelayed(t *testing.T) {
	fake := &fakeUpstream{fn: func(call int, req map[string]any) (int, string, map[string]any) {
		return 404, "model not found: " + strings.Repeat("y", 600), nil
	}}
	srv := newBoost(t, fake, Config{})
	for _, model := range []string{"missing", "missing@cot"} {
		status, resp, _ := postChat(t, srv, chatPayload(model))
		if status != 404 {
			t.Errorf("%s: status %d, want upstream 404", model, status)
		}
		msg := resp["error"].(map[string]any)["message"].(string)
		if len([]rune(msg)) != 500 || !strings.HasPrefix(msg, "model not found: ") {
			t.Errorf("%s: message len %d prefix ok=%v", model, len([]rune(msg)), strings.HasPrefix(msg, "model not found: "))
		}
	}
}

func TestUpstreamUnreachable502(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := ln.Addr().String()
	ln.Close()

	srv := httptest.NewServer(Handler(Config{Upstream: "http://" + addr}))
	defer srv.Close()

	// Passthrough wording.
	status, resp, _ := postChat(t, srv, chatPayload("qwen3-32b"))
	msg := resp["error"].(map[string]any)["message"].(string)
	if status != 502 || !strings.HasPrefix(msg, "LM Studio not reachable: ") {
		t.Errorf("passthrough: status %d message %q", status, msg)
	}
	// Strategy wording.
	status, resp, _ = postChat(t, srv, chatPayload("qwen3-32b@cot"))
	msg = resp["error"].(map[string]any)["message"].(string)
	if status != 502 || !strings.HasPrefix(msg, "upstream error: ") {
		t.Errorf("strategy: status %d message %q", status, msg)
	}
}

func TestExtractFinal(t *testing.T) {
	cases := []struct{ in, want string }{
		{"blah\nFinal answer: B", "B"},
		{"blah\nFinal answer: (c)", "C"},
		{"The answer is D.", "D"},
		{"Answer: A) because reasons", "A"},
		{"work...\nFinal answer: 42", "42"},
		{"Final answer: 42.0", "42"},
		{"Final answer: -3.5", "-3.5"},
		{"Final answer: 1/2", "0.5"},
		{"<think>Final answer: A</think>real work\nFinal answer: C", "C"},
		{"<|channel|>analysis<|message|>Final answer: A<|end|>" +
			"<|start|>assistant<|channel|>final<|message|>Done.\nFinal answer: E<|end|>", "E"},
		{"no final line here", ""},
		{"Final answer: Apple", ""},
	}
	for _, c := range cases {
		if got := extractFinal(c.in); got != c.want {
			t.Errorf("extractFinal(%q) = %q, want %q", c.in, got, c.want)
		}
	}
}

func TestVisible(t *testing.T) {
	if got := visible("<think>hidden</think>shown"); got != "shown" {
		t.Errorf("visible think = %q", got)
	}
	harmony := "<|channel|>analysis<|message|>hidden<|end|>" +
		"<|start|>assistant<|channel|>final<|message|>shown<|end|>"
	if got := visible(harmony); got != "shown" {
		t.Errorf("visible harmony = %q", got)
	}
}
