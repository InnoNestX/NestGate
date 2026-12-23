// Command nestgate is the Go core of NestGate.
//
// Implemented subcommands: version, status, doctor, gate, boost.
// The remaining shell-CLI subcommands are listed in help as not yet ported
// and exit 2 with a clear message if invoked — they are never faked.
package main

import (
	"bufio"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/XuXuClassMate/NestGate/go/internal/boost"
	"github.com/XuXuClassMate/NestGate/go/internal/gate"
)

// version is stamped at build time with -ldflags "-X main.version=...".
var version = "dev"

// notPorted lists shell-CLI subcommands with no Go implementation yet.
var notPorted = []string{
	"up", "down", "init", "model", "logs", "autostart", "share", "url",
	"admin", "uninstall", "pause", "resume", "unlock", "bench",
}

func main() {
	os.Exit(run(os.Args[1:]))
}

func run(args []string) int {
	if len(args) == 0 {
		usage(os.Stdout)
		return 0
	}
	switch args[0] {
	case "version", "--version", "-v":
		fmt.Printf("nestgate %s\n", version)
		return 0
	case "help", "--help", "-h":
		usage(os.Stdout)
		return 0
	case "status":
		return cmdStatus()
	case "doctor":
		return cmdDoctor()
	case "gate":
		return cmdGate()
	case "boost":
		return cmdBoost()
	default:
		for _, name := range notPorted {
			if args[0] == name {
				fmt.Fprintf(os.Stderr, "nestgate: %s is not yet ported to the Go core (use the shell CLI)\n", name)
				return 2
			}
		}
		fmt.Fprintf(os.Stderr, "nestgate: unknown command %q\n\n", args[0])
		usage(os.Stderr)
		return 2
	}
}

func usage(w *os.File) {
	fmt.Fprint(w, `nestgate — Go core

Usage: nestgate <command> [args]

Implemented:
  version    print version
  status     probe loopback services (LM Studio, Open WebUI, gate, boost)
  doctor     check config, secrets and ports
  gate       run the Open WebUI gate proxy (127.0.0.1:GATE_PORT, default 8081)
  boost      run the LM Studio strategy proxy (127.0.0.1:BOOST_PORT, default 1235)
  help       this help

Not yet ported (use the shell CLI):
`)
	for _, name := range notPorted {
		fmt.Fprintf(w, "  %-10s not yet ported (use the shell CLI)\n", name)
	}
}

// --- status --------------------------------------------------------------

type service struct {
	name string
	port int
}

var services = []service{
	{"LM Studio", 1234},
	{"Open WebUI", 8080},
	{"gate", 8081},
	{"boost", 1235},
}

func probe(port int) bool {
	conn, err := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), 500*time.Millisecond)
	if err != nil {
		return false
	}
	_ = conn.Close()
	return true
}

func cmdStatus() int {
	fmt.Printf("%-12s %-6s %s\n", "SERVICE", "PORT", "STATUS")
	for _, svc := range services {
		status := "down"
		if probe(svc.port) {
			status = "up"
		}
		fmt.Printf("%-12s %-6d %s\n", svc.name, svc.port, status)
	}
	return 0
}

// --- doctor --------------------------------------------------------------

type check struct {
	level  string // PASS, WARN or FAIL
	name   string
	detail string
	fix    string
}

func cmdDoctor() int {
	home, _ := os.UserHomeDir()
	configDir := filepath.Join(home, ".config", "nestgate")
	secretsPath := filepath.Join(configDir, "secrets.env")

	var checks []check

	if info, err := os.Stat(configDir); err == nil && info.IsDir() {
		checks = append(checks, check{"PASS", "config dir", configDir + " exists", ""})
	} else {
		checks = append(checks, check{"FAIL", "config dir", configDir + " missing",
			"mkdir -p " + configDir + " (or run: nestgate init, via the shell CLI)"})
	}

	secrets := map[string]string{}
	if info, err := os.Stat(secretsPath); err == nil {
		if perm := info.Mode().Perm(); perm == 0o600 {
			checks = append(checks, check{"PASS", "secrets.env", "exists with permissions 0600", ""})
		} else {
			checks = append(checks, check{"FAIL", "secrets.env",
				fmt.Sprintf("permissions are %04o, want 0600", perm),
				"chmod 600 " + secretsPath})
		}
		secrets = readSecretsEnv(secretsPath)
	} else {
		checks = append(checks, check{"FAIL", "secrets.env", secretsPath + " missing",
			"create it with GATE_SECRET=<at least 32 random chars>, then chmod 600 " + secretsPath})
	}

	secret := os.Getenv("GATE_SECRET")
	source := "environment"
	if secret == "" {
		secret = secrets["GATE_SECRET"]
		source = "secrets.env"
	}
	// Never print the secret value.
	if len(secret) >= gate.MinSecretLen {
		checks = append(checks, check{"PASS", "GATE_SECRET",
			fmt.Sprintf("present (>= %d chars, from %s)", gate.MinSecretLen, source), ""})
	} else if secret == "" {
		checks = append(checks, check{"FAIL", "GATE_SECRET", "not set in environment or secrets.env",
			"set GATE_SECRET (at least 32 random chars) in " + secretsPath})
	} else {
		checks = append(checks, check{"FAIL", "GATE_SECRET",
			fmt.Sprintf("too short (need at least %d chars, from %s)", gate.MinSecretLen, source),
			"replace GATE_SECRET in " + secretsPath + " with at least 32 random chars"})
	}

	for _, svc := range services {
		name := fmt.Sprintf("port %d (%s)", svc.port, svc.name)
		if probe(svc.port) {
			checks = append(checks, check{"PASS", name,
				"listening (probed on 127.0.0.1; NestGate services bind loopback only — " +
					"if you exposed this port yourself, undo that)", ""})
		} else {
			checks = append(checks, check{"WARN", name, "not listening on 127.0.0.1",
				"start it (nestgate up via the shell CLI, or nestgate gate/boost for those two) " +
					"if you expect it to be running"})
		}
	}

	failed := false
	for _, c := range checks {
		fmt.Printf("[%s] %s: %s\n", c.level, c.name, c.detail)
		if c.level != "PASS" && c.fix != "" {
			fmt.Printf("       fix: %s\n", c.fix)
		}
		if c.level == "FAIL" {
			failed = true
		}
	}
	if failed {
		return 1
	}
	return 0
}

// readSecretsEnv parses KEY=VALUE lines (optional export prefix, optional
// quotes). Values are returned to the caller only for length checks; doctor
// never prints them.
func readSecretsEnv(path string) map[string]string {
	out := map[string]string{}
	f, err := os.Open(path)
	if err != nil {
		return out
	}
	defer f.Close()
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		line = strings.TrimPrefix(line, "export ")
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		value = strings.TrimSpace(value)
		if len(value) >= 2 {
			if (value[0] == '"' && value[len(value)-1] == '"') ||
				(value[0] == '\'' && value[len(value)-1] == '\'') {
				value = value[1 : len(value)-1]
			}
		}
		out[strings.TrimSpace(key)] = value
	}
	return out
}

// --- gate / boost --------------------------------------------------------

func cmdGate() int {
	cfg, err := gate.ConfigFromEnv()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	if err := gate.Run(cfg); err != nil {
		if errors.Is(err, gate.ErrSecretTooShort) {
			fmt.Fprintln(os.Stderr, err)
			return 2
		}
		fmt.Fprintf(os.Stderr, "webui-gate: %v\n", err)
		return 1
	}
	return 0
}

func cmdBoost() int {
	cfg, err := boost.ConfigFromEnv()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	if err := boost.Run(cfg); err != nil {
		fmt.Fprintf(os.Stderr, "boost: %v\n", err)
		return 1
	}
	return 0
}
