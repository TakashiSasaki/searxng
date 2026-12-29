package main

import (
	"context"
	"crypto/rsa"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"runtime/debug"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func version() string {
	b, ok := debug.ReadBuildInfo()
	if !ok {
		return "unknown"
	}
	var rev, dirty string
	for _, s := range b.Settings {
		if s.Key == "vcs.revision" {
			rev = s.Value
		}
		if s.Key == "vcs.modified" && s.Value != "false" {
			dirty = ".dirty"
		}
	}
	if len(rev) < 12 {
		return "unversioned"
	}
	return "v1.0.0+local." + rev[:12] + dirty
}

func subjects(raw []byte) (map[string]bool, error) {
	ids := map[string]bool{}
	format := regexp.MustCompile(`^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$`)
	for _, id := range strings.Fields(string(raw)) {
		if !format.MatchString(id) {
			return nil, errors.New("invalid subject")
		}
		ids[id] = true
	}
	if len(ids) == 0 {
		return nil, errors.New("empty allowlist")
	}
	return ids, nil
}

func run() error {
	if os.Getenv("LISTEN_FDS") != "1" || os.Getenv("LISTEN_PID") != strconv.Itoa(os.Getpid()) {
		return errors.New("require a single systemd socket")
	}
	fd := os.NewFile(3, "systemd")
	if fd == nil {
		return errors.New("missing socket")
	}
	ln, err := net.FileListener(fd)
	fd.Close()
	if err != nil {
		return err
	}
	defer ln.Close()
	if ln.Addr().Network() != "unix" {
		return errors.New("require UNIX listener")
	}
	d := os.Getenv("CREDENTIALS_DIRECTORY")
	if !filepath.IsAbs(d) {
		return errors.New("missing credential directory")
	}
	raw, err := os.ReadFile(filepath.Join(d, "subjects"))
	if err != nil {
		return err
	}
	ids, err := subjects(raw)
	if err != nil {
		return err
	}
	client := localIssuer()
	keys := &keyCache{fetch: func() (map[string]*rsa.PublicKey, error) { return fetchKeys(client) }}
	handler := gateway{verification{keys, ids}, backend()}
	s := http.Server{Handler: handler, ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 30 * time.Second,
		IdleTimeout: 60 * time.Second, MaxHeaderBytes: 32 << 10, ErrorLog: log.New(io.Discard, "", 0)}
	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer cancel()
	done := make(chan struct{})
	go func() {
		defer close(done)
		<-ctx.Done()
		stop, cancel := context.WithTimeout(context.Background(), 12*time.Second)
		defer cancel()
		_ = s.Shutdown(stop)
	}()
	log.Printf("MCP OAuth gateway %s ready", version())
	err = s.Serve(ln)
	if !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	<-done
	return nil
}

func main() {
	if len(os.Args) == 2 && os.Args[1] == "--version" {
		println(version())
		return
	}
	if err := run(); err != nil {
		log.Fatal(err)
	}
}
