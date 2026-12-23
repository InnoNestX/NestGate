package boost

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Exact prompts, shared with lib/boost.py.
const (
	COTSystem = "Think through the problem step by step before answering. Check each step. Finish with a line of the form: Final answer: <answer>"

	VerifyPrompt = "Here is a draft answer to the user's last message.\n\n<draft>\n{draft}\n</draft>\n\nCheck the draft carefully for mistakes in reasoning, facts, calculations or code. Then write the complete, corrected final answer for the user. Finish with a line of the form: Final answer: <answer>"

	PickPrompt = "Several independent answers to the user's last message follow.\n\n{answers}\n\nWrite the single best final answer: the one most consistent with the majority and best reasoned. Finish with a line of the form: Final answer: <answer>"
)

func (s *server) upstreamRequestCtx(ctx context.Context, method, path string, body io.Reader, headers http.Header) (*http.Response, error) {
	req, err := http.NewRequestWithContext(ctx, method, s.upstreamURL(path), body)
	if err != nil {
		return nil, err
	}
	if headers != nil {
		req.Header = headers.Clone()
		stripHopHeaders(req.Header)
		req.Header.Del("Host")
	}
	return s.cfg.Client.Do(req)
}

// handleChat serves POST /v1/chat/completions.
func (s *server) handleChat(w http.ResponseWriter, r *http.Request) {
	raw, err := io.ReadAll(r.Body)
	if err != nil {
		writeError(w, http.StatusBadRequest, "invalid JSON: "+err.Error())
		return
	}
	var body map[string]any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(&body); err != nil || body == nil {
		msg := "invalid JSON"
		if err != nil {
			msg += ": " + err.Error()
		}
		writeError(w, http.StatusBadRequest, msg)
		return
	}
	model, _ := body["model"].(string)
	at := strings.LastIndex(model, "@")
	if at < 0 {
		// Plain model: raw passthrough, streaming preserved.
		s.rawProxy(w, r, raw)
		return
	}
	base, strategy := model[:at], model[at+1:]

	if pluginStrategies[strategy] {
		writeError(w, http.StatusNotImplemented,
			fmt.Sprintf("strategy %s is not yet ported to the Go core; use the Python boost for it", strategy))
		return
	}
	if !knownStrategy(strategy) {
		writeError(w, http.StatusBadRequest, "unknown strategy "+strategy)
		return
	}
	// think-<plugin> is likewise unported.
	if rest, ok := strings.CutPrefix(strategy, "think-"); ok && pluginStrategies[rest] {
		writeError(w, http.StatusNotImplemented,
			fmt.Sprintf("strategy %s is not yet ported to the Go core; use the Python boost for it", strategy))
		return
	}

	messages, _ := body["messages"].([]any)
	stream, _ := body["stream"].(bool)

	start := time.Now()
	runner := &runner{s: s, ctx: r.Context(), body: body, base: base}
	text, usage, err := runner.run(strategy, cloneMessages(messages))
	if err != nil {
		relayUpstreamError(w, err, "upstream error")
		return
	}
	secs := math.Round(time.Since(start).Seconds()*100) / 100
	created := time.Now().Unix()
	id := fmt.Sprintf("boost-%d", time.Now().UnixMilli())

	if stream {
		writeStream(w, id, created, model, text)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"id":      id,
		"object":  "chat.completion",
		"created": created,
		"model":   model,
		"choices": []any{map[string]any{
			"index":         0,
			"message":       map[string]any{"role": "assistant", "content": text},
			"finish_reason": "stop",
		}},
		"usage": usage,
		"boost": map[string]any{"strategy": strategy, "secs": secs},
	})
}

// writeStream emits the final text as SSE chat.completion.chunk deltas of
// 400 chars, a finish_reason stop chunk, then data: [DONE]. Each write is
// flushed.
func writeStream(w http.ResponseWriter, id string, created int64, model, text string) {
	h := w.Header()
	h.Set("Content-Type", "text/event-stream")
	h.Set("Cache-Control", "no-cache")
	h.Set("X-Accel-Buffering", "no")
	w.WriteHeader(http.StatusOK)
	flusher, _ := w.(http.Flusher)
	send := func(payload any) {
		b, _ := json.Marshal(payload)
		_, _ = fmt.Fprintf(w, "data: %s\n\n", b)
		if flusher != nil {
			flusher.Flush()
		}
	}
	chunk := func(delta map[string]any, finish any) map[string]any {
		return map[string]any{
			"id":      id,
			"object":  "chat.completion.chunk",
			"created": created,
			"model":   model,
			"choices": []any{map[string]any{
				"index":         0,
				"delta":         delta,
				"finish_reason": finish,
			}},
		}
	}
	runes := []rune(text)
	for i := 0; i < len(runes); i += 400 {
		end := i + 400
		if end > len(runes) {
			end = len(runes)
		}
		send(chunk(map[string]any{"content": string(runes[i:end])}, nil))
	}
	send(chunk(map[string]any{}, "stop"))
	_, _ = io.WriteString(w, "data: [DONE]\n\n")
	if flusher != nil {
		flusher.Flush()
	}
}

// knownStrategy reports whether strategy is implemented in the Go core
// (plugin strategies are handled separately with 501).
func knownStrategy(strategy string) bool {
	switch strategy {
	case "cot", "verify", "think":
		return true
	}
	if _, ok := parseSC(strategy); ok {
		return true
	}
	if rest, ok := strings.CutPrefix(strategy, "think-"); ok && rest != "" {
		return knownStrategy(rest) || pluginStrategies[rest]
	}
	return false
}

// parseSC parses "sc<N>" with N>=2.
func parseSC(strategy string) (int, bool) {
	rest, ok := strings.CutPrefix(strategy, "sc")
	if !ok || rest == "" {
		return 0, false
	}
	n, err := strconv.Atoi(rest)
	if err != nil || n < 2 || strconv.Itoa(n) != rest {
		return 0, false
	}
	return n, true
}

// runner executes one strategy request against the upstream.
type runner struct {
	s         *server
	ctx       context.Context
	body      map[string]any // original request body
	base      string         // base model (without @strategy)
	overrides map[string]any // applied to every completion (e.g. max_tokens)
}

// run executes strategy over messages and returns the final text and the
// summed usage (integer fields only).
func (r *runner) run(strategy string, messages []any) (string, map[string]any, error) {
	switch {
	case strategy == "cot":
		text, usage, err := r.complete(cotMessages(messages), nil)
		return text, usage, err

	case strategy == "verify":
		draft, usage, err := r.complete(cotMessages(messages), nil)
		if err != nil {
			return "", nil, err
		}
		verifyMsgs := append(cloneMessages(messages), map[string]any{
			"role":    "user",
			"content": strings.Replace(VerifyPrompt, "{draft}", visible(draft), 1),
		})
		text, usage2, err := r.complete(verifyMsgs, nil)
		if err != nil {
			return "", nil, err
		}
		return text, sumUsage(usage, usage2), nil

	case strategy == "think":
		switched, applied := nativeThink(messages, r.base)
		if !applied {
			return r.run("cot", messages)
		}
		return r.complete(switched, nil)

	case strings.HasPrefix(strategy, "think-"):
		rest := strings.TrimPrefix(strategy, "think-")
		// Raise max_tokens to at least 4096 for the whole run.
		sub := *r
		sub.overrides = cloneMap(r.overrides)
		if sub.overrides == nil {
			sub.overrides = map[string]any{}
		}
		if cur, ok := numericValue(sub.overrides["max_tokens"]); !ok || cur < 4096 {
			if bodyMax, ok := numericValue(r.body["max_tokens"]); ok && bodyMax > 4096 {
				sub.overrides["max_tokens"] = r.body["max_tokens"]
			} else {
				sub.overrides["max_tokens"] = 4096
			}
		}
		switched, applied := nativeThink(messages, r.base)
		if !applied {
			// No native switch for this model: run the rest strategy as-is.
			return sub.run(rest, messages)
		}
		if rest == "think" {
			return sub.complete(switched, nil)
		}
		return sub.run(rest, switched)

	default:
		if n, ok := parseSC(strategy); ok {
			return r.runSC(n, messages)
		}
		return "", nil, fmt.Errorf("unknown strategy %s", strategy)
	}
}

// runSC runs N cot completions in parallel (capped), votes on the extracted
// final answers, and falls back to a pick completion when nothing extracts.
func (r *runner) runSC(n int, messages []any) (string, map[string]any, error) {
	temp := any(0.7)
	if v, present := r.body["temperature"]; present && v != nil {
		if f, ok := numericValue(v); ok && f != 0 {
			temp = v
		}
	}
	overrides := map[string]any{"temperature": temp}

	type result struct {
		text  string
		usage map[string]any
		err   error
	}
	results := make([]result, n)
	sem := make(chan struct{}, r.s.cfg.Parallel)
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			text, usage, err := r.complete(cotMessages(messages), overrides)
			results[i] = result{text, usage, err}
		}(i)
	}
	wg.Wait()

	usage := map[string]any{}
	for _, res := range results {
		if res.err != nil {
			return "", nil, res.err
		}
		usage = sumUsage(usage, res.usage)
	}

	// Majority (plurality) vote over extracted finals; ties go to the
	// answer encountered first, winner is the first text carrying it.
	counts := map[string]int{}
	finals := make([]string, n)
	best, bestCount := "", 0
	for i, res := range results {
		finals[i] = extractFinal(res.text)
		if finals[i] == "" {
			continue
		}
		counts[finals[i]]++
		if counts[finals[i]] > bestCount {
			best, bestCount = finals[i], counts[finals[i]]
		}
	}
	if best != "" {
		for i, res := range results {
			if finals[i] == best {
				return res.text, usage, nil
			}
		}
	}

	// No extractable votes: ask the model to pick the best answer.
	parts := make([]string, n)
	for i, res := range results {
		parts[i] = fmt.Sprintf("<answer %d>\n%s\n</answer %d>", i+1, visible(res.text), i+1)
	}
	pickMsgs := append(cloneMessages(messages), map[string]any{
		"role":    "user",
		"content": strings.Replace(PickPrompt, "{answers}", strings.Join(parts, "\n\n"), 1),
	})
	text, usage2, err := r.complete(pickMsgs, nil)
	if err != nil {
		return "", nil, err
	}
	return text, sumUsage(usage, usage2), nil
}

// complete makes one upstream completion: the original body minus
// stream/n/messages/stream_options, model set to the base model, messages
// replaced, stream=false, overrides applied (runner overrides first, then
// per-call overrides).
func (r *runner) complete(messages []any, overrides map[string]any) (string, map[string]any, error) {
	payload := make(map[string]any, len(r.body)+2)
	for k, v := range r.body {
		switch k {
		case "stream", "n", "messages", "stream_options":
			continue
		}
		payload[k] = v
	}
	payload["model"] = r.base
	payload["messages"] = messages
	payload["stream"] = false
	for k, v := range r.overrides {
		payload[k] = v
	}
	for k, v := range overrides {
		payload[k] = v
	}
	raw, err := json.Marshal(payload)
	if err != nil {
		return "", nil, err
	}
	headers := http.Header{"Content-Type": []string{"application/json"}}
	resp, err := r.s.upstreamRequestCtx(r.ctx, http.MethodPost, "/v1/chat/completions", bytes.NewReader(raw), headers)
	if err != nil {
		return "", nil, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return "", nil, err
	}
	if resp.StatusCode >= 400 {
		return "", nil, &upstreamHTTPError{status: resp.StatusCode, body: first500(body)}
	}
	var parsed struct {
		Choices []struct {
			Message struct {
				Content json.RawMessage `json:"content"`
			} `json:"message"`
		} `json:"choices"`
		Usage map[string]any `json:"usage"`
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	if err := dec.Decode(&parsed); err != nil {
		return "", nil, fmt.Errorf("invalid upstream completion response: %w", err)
	}
	text := ""
	if len(parsed.Choices) > 0 {
		text = contentText(parsed.Choices[0].Message.Content)
	}
	return text, intUsage(parsed.Usage), nil
}

// contentText extracts text from a message content that is either a string
// or an array of parts.
func contentText(raw json.RawMessage) string {
	if len(raw) == 0 {
		return ""
	}
	var s string
	if err := json.Unmarshal(raw, &s); err == nil {
		return s
	}
	var parts []map[string]any
	if err := json.Unmarshal(raw, &parts); err == nil {
		var b strings.Builder
		for _, p := range parts {
			if t, ok := p["text"].(string); ok {
				b.WriteString(t)
			}
		}
		return b.String()
	}
	return ""
}

// --- message manipulation ------------------------------------------------

func cloneMessages(messages []any) []any {
	if messages == nil {
		return []any{}
	}
	raw, err := json.Marshal(messages)
	if err != nil {
		return append([]any(nil), messages...)
	}
	var out []any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(&out); err != nil {
		return append([]any(nil), messages...)
	}
	return out
}

func cloneMap(m map[string]any) map[string]any {
	if m == nil {
		return nil
	}
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = v
	}
	return out
}

func messageRole(m any) string {
	if mm, ok := m.(map[string]any); ok {
		role, _ := mm["role"].(string)
		return role
	}
	return ""
}

// appendToContent appends extra to a message's content, handling both string
// content and content-part arrays. prefix=true puts extra first.
func editContent(msg map[string]any, extra string, prefix bool) {
	switch c := msg["content"].(type) {
	case string:
		if prefix {
			msg["content"] = extra + c
		} else {
			msg["content"] = c + extra
		}
	case []any:
		part := map[string]any{"type": "text", "text": extra}
		if prefix {
			msg["content"] = append([]any{part}, c...)
		} else {
			msg["content"] = append(c, part)
		}
	case nil:
		msg["content"] = extra
	default:
		msg["content"] = extra
	}
}

// cotMessages returns messages with COTSystem appended to the system message
// (or inserted as a new system message first).
func cotMessages(messages []any) []any {
	out := cloneMessages(messages)
	for _, m := range out {
		if messageRole(m) == "system" {
			editContent(m.(map[string]any), "\n\n"+COTSystem, false)
			return out
		}
	}
	return append([]any{map[string]any{"role": "system", "content": COTSystem}}, out...)
}

// nativeThink applies the model's native thinking switch. It returns the
// switched messages and whether a switch applied (false for other models,
// where callers fall back to cot / the rest strategy).
func nativeThink(messages []any, baseModel string) ([]any, bool) {
	lower := strings.ToLower(baseModel)
	switch {
	case strings.Contains(lower, "gemma"):
		out := cloneMessages(messages)
		for _, m := range out {
			if messageRole(m) == "system" {
				editContent(m.(map[string]any), "<|think|>\n", true)
				return out, true
			}
		}
		return append([]any{map[string]any{"role": "system", "content": "<|think|>"}}, out...), true
	case strings.Contains(lower, "qwen"):
		out := cloneMessages(messages)
		for i := len(out) - 1; i >= 0; i-- {
			if messageRole(out[i]) == "user" {
				editContent(out[i].(map[string]any), " /think", false)
				return out, true
			}
		}
		return messages, false
	default:
		return messages, false
	}
}

// --- visible text / final-answer extraction ------------------------------

var (
	thinkBlockRe = regexp.MustCompile(`(?is)<think>.*?</think>`)
	thinkOpenRe  = regexp.MustCompile(`(?is)<think>.*$`)
	// Harmony final channel: <|channel|>final<|message|>...<|end|>
	harmonyFinalRe = regexp.MustCompile(`(?is)<\|channel\|>\s*final\s*<\|message\|>(.*?)(?:<\|end\|>|<\|start\|>|$)`)
	// Harmony non-final channels (analysis/commentary) are reasoning.
	harmonyOtherRe = regexp.MustCompile(`(?is)<\|channel\|>\s*(?:analysis|commentary)\s*<\|message\|>.*?(?:<\|end\|>|$)`)
	harmonyTokenRe = regexp.MustCompile(`<\|[^|]*\|>`)
)

// visible strips <think>...</think> blocks and harmony channel markup,
// returning the user-visible answer text.
func visible(text string) string {
	if matches := harmonyFinalRe.FindAllStringSubmatch(text, -1); len(matches) > 0 {
		text = matches[len(matches)-1][1]
	} else {
		text = harmonyOtherRe.ReplaceAllString(text, "")
	}
	text = thinkBlockRe.ReplaceAllString(text, "")
	text = thinkOpenRe.ReplaceAllString(text, "")
	text = harmonyTokenRe.ReplaceAllString(text, "")
	return strings.TrimSpace(text)
}

var (
	// Letter A-J after "final answer" / "the answer is" / "answer",
	// with optional colon and/or parentheses: "Final answer: (B)".
	letterFinalRe = regexp.MustCompile(`(?i)(?:final answer|the answer is|answer)\s*(?:is\s*)?[:\)]?\s*\(?\s*([A-J])(?:\s*[\)\.\,\:]|\s*$|\s*$)`)
	// Number after "final answer" / "answer".
	numberFinalRe = regexp.MustCompile(`(?i)(?:final answer|the answer is|answer)\s*(?:is\s*)?[:\)]?\s*\(?\s*\$?\s*(-?\d[\d,]*(?:\.\d+)?(?:/\d+)?)`)
)

// extractFinal pulls the final answer (letter A-J, else number) out of a
// completion, or "" if none is present. The last match wins, since the
// final answer is stated at the end.
func extractFinal(text string) string {
	v := visible(text)
	if matches := letterFinalRe.FindAllStringSubmatch(v, -1); len(matches) > 0 {
		return strings.ToUpper(matches[len(matches)-1][1])
	}
	if matches := numberFinalRe.FindAllStringSubmatch(v, -1); len(matches) > 0 {
		return normalizeNumber(matches[len(matches)-1][1])
	}
	return ""
}

func normalizeNumber(s string) string {
	s = strings.ReplaceAll(s, ",", "")
	if strings.Contains(s, "/") {
		parts := strings.SplitN(s, "/", 2)
		num, err1 := strconv.ParseFloat(parts[0], 64)
		den, err2 := strconv.ParseFloat(parts[1], 64)
		if err1 == nil && err2 == nil && den != 0 {
			return formatNumber(num / den)
		}
		return s
	}
	if f, err := strconv.ParseFloat(s, 64); err == nil {
		return formatNumber(f)
	}
	return s
}

func formatNumber(f float64) string {
	if f == math.Trunc(f) && math.Abs(f) < 1e15 {
		return strconv.FormatInt(int64(f), 10)
	}
	return strconv.FormatFloat(f, 'g', -1, 64)
}

// --- usage ---------------------------------------------------------------

func numericValue(v any) (float64, bool) {
	switch n := v.(type) {
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	case float64:
		return n, true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	}
	return 0, false
}

// intUsage keeps only integer-valued usage fields.
func intUsage(usage map[string]any) map[string]any {
	out := map[string]any{}
	for k, v := range usage {
		if f, ok := numericValue(v); ok && f == math.Trunc(f) {
			out[k] = int64(f)
		}
	}
	return out
}

func sumUsage(a, b map[string]any) map[string]any {
	out := intUsage(a)
	for k, v := range intUsage(b) {
		if cur, ok := out[k].(int64); ok {
			out[k] = cur + v.(int64)
		} else {
			out[k] = v
		}
	}
	return out
}
