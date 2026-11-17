// VoidLink in-app tunnel.
//
// iOS only lets an app create a system VPN with the NetworkExtension entitlement, which a free developer team
// doesn't get. Instead this embeds Tailscale (tsnet: userspace WireGuard + netstack) in the app and forwards
// Sunshine's ports from 127.0.0.1 to the PC's tailnet address. VoidLink then reaches the PC at 127.0.0.1 when
// none of its normal addresses answer, with no VPN app and no system VPN.
//
// Tailscale picks the path itself: direct UDP (hole-punched, PC tailscaled listens on 443) when the network
// allows it, else its DERP relays over HTTPS on TCP 443, which gets through any network that allows web
// browsing.
//
// Built with -buildmode=c-archive and linked into VoidLink; see build.sh.
package main

/*
#include <stdlib.h>
*/
import "C"

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"tailscale.com/ipn/ipnstate"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
)

// Sunshine's default ports (base 47989).
var (
	tcpPorts = []int{47984, 47989, 48010}
	udpPorts = []int{47998, 47999, 48000, 48001, 48002, 48010}
)

const udpIdle = 90 * time.Second

type tunnel struct {
	mu      sync.Mutex
	srv     *tsnet.Server
	dir     string
	log     *os.File
	target  netip.Addr // PC's tailnet IPv4
	want    string     // host name VoidLink asked for (normalised)
	hints   []netip.Addr
	err     string
	ping    *ipnstate.PingResult
	pingAt  time.Time
	lns     []io.Closer
	started bool
	ctx     context.Context
	cancel  context.CancelFunc
}

var T tunnel

func (t *tunnel) logf(format string, a ...any) {
	t.mu.Lock()
	f := t.log
	t.mu.Unlock()
	if f == nil {
		return
	}
	fmt.Fprintf(f, "%s %s\n", time.Now().Format("2006-01-02 15:04:05.000"), fmt.Sprintf(format, a...))
}

func norm(s string) string {
	s = strings.ToLower(s)
	var b strings.Builder
	for _, r := range s {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// resolveTarget finds the PC among the tailnet peers: by name first, then by an address VoidLink already knows.
func (t *tunnel) resolveTarget(st *ipnstate.Status) {
	t.mu.Lock()
	want, hints := t.want, t.hints
	t.mu.Unlock()
	var found netip.Addr
	for _, p := range st.Peer {
		if len(p.TailscaleIPs) == 0 {
			continue
		}
		dn := strings.SplitN(p.DNSName, ".", 2)[0]
		if want != "" && (norm(p.HostName) == want || norm(dn) == want) {
			found = p.TailscaleIPs[0]
			break
		}
		for _, ip := range p.TailscaleIPs {
			for _, h := range hints {
				if ip == h {
					found = p.TailscaleIPs[0]
				}
			}
		}
	}
	if found.IsValid() {
		t.mu.Lock()
		if t.target != found {
			t.target = found
			t.mu.Unlock()
			t.logf("target %s", found)
			return
		}
		t.mu.Unlock()
	}
}

func (t *tunnel) getTarget() (netip.Addr, error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if !t.target.IsValid() {
		return netip.Addr{}, errors.New("PC not found on tailnet")
	}
	return t.target, nil
}

func (t *tunnel) serveTCP(port int) error {
	ln, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil {
		return err
	}
	t.lns = append(t.lns, ln)
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go t.pipeTCP(c, port)
		}
	}()
	return nil
}

func (t *tunnel) pipeTCP(c net.Conn, port int) {
	defer c.Close()
	ip, err := t.getTarget()
	if err != nil {
		return
	}
	ctx, cancel := context.WithTimeout(t.ctx, 10*time.Second)
	r, err := t.srv.Dial(ctx, "tcp", netip.AddrPortFrom(ip, uint16(port)).String())
	cancel()
	if err != nil {
		t.logf("tcp %d dial: %v", port, err)
		return
	}
	defer r.Close()
	done := make(chan struct{}, 2)
	go func() { io.Copy(r, c); r.(interface{ CloseWrite() error }).CloseWrite(); done <- struct{}{} }()
	go func() {
		io.Copy(c, r)
		if cw, ok := c.(*net.TCPConn); ok {
			cw.CloseWrite()
		}
		done <- struct{}{}
	}()
	<-done
	<-done
}

type udpSess struct {
	remote net.PacketConn
	last   time.Time
}

func (t *tunnel) serveUDP(port int) error {
	ln, err := net.ListenPacket("udp", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil {
		return err
	}
	t.lns = append(t.lns, ln)
	var mu sync.Mutex
	sess := map[string]*udpSess{}
	go func() { // reap idle sessions
		tk := time.NewTicker(15 * time.Second)
		defer tk.Stop()
		for {
			select {
			case <-t.ctx.Done():
				return
			case <-tk.C:
			}
			mu.Lock()
			for k, s := range sess {
				if time.Since(s.last) > udpIdle {
					s.remote.Close()
					delete(sess, k)
				}
			}
			mu.Unlock()
		}
	}()
	go func() {
		buf := make([]byte, 65535)
		for {
			n, from, err := ln.ReadFrom(buf)
			if err != nil {
				return
			}
			ip, err := t.getTarget()
			if err != nil {
				continue
			}
			key := from.String()
			mu.Lock()
			s := sess[key]
			if s == nil {
				self4, _ := t.srv.TailscaleIPs()
				rc, err := t.srv.ListenPacket("udp", netip.AddrPortFrom(self4, 0).String())
				if err != nil {
					mu.Unlock()
					t.logf("udp %d listen: %v", port, err)
					continue
				}
				s = &udpSess{remote: rc}
				sess[key] = s
				go func(rc net.PacketConn, client net.Addr) {
					b := make([]byte, 65535)
					for {
						n, _, err := rc.ReadFrom(b)
						if err != nil {
							return
						}
						ln.WriteTo(b[:n], client)
						mu.Lock()
						if s := sess[client.String()]; s != nil {
							s.last = time.Now()
						}
						mu.Unlock()
					}
				}(rc, from)
			}
			s.last = time.Now()
			rc := s.remote
			mu.Unlock()
			rc.WriteTo(buf[:n], net.UDPAddrFromAddrPort(netip.AddrPortFrom(ip, uint16(port))))
		}
	}()
	return nil
}

// watch keeps the target resolved, measures the path and logs changes.
func (t *tunnel) watch() {
	lc, err := t.srv.LocalClient()
	if err != nil {
		t.setErr(err)
		return
	}
	lastLine := ""
	for {
		ctx, cancel := context.WithTimeout(t.ctx, 5*time.Second)
		st, err := lc.Status(ctx)
		cancel()
		if t.ctx.Err() != nil {
			return
		}
		if err == nil {
			t.resolveTarget(st)
			line := st.BackendState
			if ip, e := t.getTarget(); e == nil && st.BackendState == "Running" {
				pctx, pc := context.WithTimeout(t.ctx, 5*time.Second)
				pr, perr := lc.Ping(pctx, ip, tailcfg.PingDisco)
				pc()
				t.mu.Lock()
				if perr == nil {
					t.ping, t.pingAt = pr, time.Now()
				} else {
					t.ping = &ipnstate.PingResult{Err: perr.Error()}
				}
				t.mu.Unlock()
				if pr != nil {
					path := "direct " + pr.Endpoint
					if pr.DERPRegionCode != "" {
						path = "relay " + pr.DERPRegionCode
					}
					line += " " + path
				}
			}
			if line != lastLine {
				t.logf("state %s", line)
				lastLine = line
			}
		}
		select {
		case <-t.ctx.Done():
			return
		case <-time.After(10 * time.Second):
		}
	}
}

func (t *tunnel) setErr(err error) {
	t.mu.Lock()
	t.err = err.Error()
	t.mu.Unlock()
	t.logf("error %v", err)
}

func (t *tunnel) start(dir, hostname string) error {
	t.mu.Lock()
	if t.started {
		t.mu.Unlock()
		return nil
	}
	t.started = true
	t.dir = dir
	os.MkdirAll(dir, 0o700)
	t.log, _ = os.OpenFile(filepath.Join(dir, "tunnel.log"), os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if fi, err := os.Stat(filepath.Join(dir, "tunnel.log")); err == nil && fi.Size() > 2<<20 {
		t.log.Truncate(0)
	}
	t.ctx, t.cancel = context.WithCancel(context.Background())
	// No log upload to Tailscale.
	os.Setenv("TS_NO_LOGS_NO_SUPPORT", "true")
	t.srv = &tsnet.Server{
		Dir:      filepath.Join(dir, "tsnet"),
		Hostname: hostname,
		Logf:     func(string, ...any) {},
		UserLogf: func(f string, a ...any) { T.logf("ts: "+f, a...) },
	}
	t.mu.Unlock()
	t.logf("starting as %s", hostname)
	if err := t.srv.Start(); err != nil {
		t.setErr(err)
		return err
	}
	var errs []string
	for _, p := range tcpPorts {
		if err := t.serveTCP(p); err != nil {
			errs = append(errs, err.Error())
		}
	}
	for _, p := range udpPorts {
		if err := t.serveUDP(p); err != nil {
			errs = append(errs, err.Error())
		}
	}
	if len(errs) > 0 {
		t.setErr(errors.New(strings.Join(errs, "; ")))
	}
	go t.watch()
	return nil
}

func (t *tunnel) stop() {
	t.mu.Lock()
	if !t.started {
		t.mu.Unlock()
		return
	}
	t.started = false
	t.cancel()
	for _, l := range t.lns {
		l.Close()
	}
	t.lns = nil
	srv := t.srv
	t.srv = nil
	t.ping = nil
	t.mu.Unlock()
	srv.Close()
	t.logf("stopped")
}

type statusJSON struct {
	Running   bool    `json:"running"`
	State     string  `json:"state"`
	AuthURL   string  `json:"authURL,omitempty"`
	SelfIP    string  `json:"selfIP,omitempty"`
	Target    string  `json:"target,omitempty"`
	Path      string  `json:"path,omitempty"` // "direct" or "relay"
	Endpoint  string  `json:"endpoint,omitempty"`
	Relay     string  `json:"relay,omitempty"`
	LatencyMs float64 `json:"latencyMs,omitempty"`
	Error     string  `json:"error,omitempty"`
}

func (t *tunnel) status() statusJSON {
	t.mu.Lock()
	srv, started := t.srv, t.started
	out := statusJSON{Running: started, Error: t.err}
	if t.target.IsValid() {
		out.Target = t.target.String()
	}
	if p := t.ping; p != nil && time.Since(t.pingAt) < 40*time.Second {
		if p.Err != "" {
			out.Error = p.Err
		} else {
			out.LatencyMs = p.LatencySeconds * 1000
			out.Endpoint = p.Endpoint
			out.Relay = p.DERPRegionCode
			out.Path = "direct"
			if p.DERPRegionCode != "" {
				out.Path = "relay"
			}
		}
	}
	t.mu.Unlock()
	if !started || srv == nil {
		out.State = "Stopped"
		return out
	}
	lc, err := srv.LocalClient()
	if err == nil {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		st, err := lc.StatusWithoutPeers(ctx)
		cancel()
		if err == nil {
			out.State = st.BackendState
			out.AuthURL = st.AuthURL
			if len(st.TailscaleIPs) > 0 {
				out.SelfIP = st.TailscaleIPs[0].String()
			}
		}
	}
	return out
}

//export VLTunnelStart
func VLTunnelStart(dir, hostname *C.char) C.int {
	if err := T.start(C.GoString(dir), C.GoString(hostname)); err != nil {
		return 1
	}
	return 0
}

//export VLTunnelStop
func VLTunnelStop() { T.stop() }

// VLTunnelSetTarget tells the tunnel which PC to forward to: its name and any addresses VoidLink knows for it
// (comma separated); tailnet addresses among them are matched against the peers.
//
//export VLTunnelSetTarget
func VLTunnelSetTarget(name, addrs *C.char) {
	var hints []netip.Addr
	for _, a := range strings.Split(C.GoString(addrs), ",") {
		if ip, err := netip.ParseAddr(strings.TrimSpace(a)); err == nil {
			hints = append(hints, ip)
		}
	}
	T.mu.Lock()
	T.want, T.hints = norm(C.GoString(name)), hints
	T.mu.Unlock()
}

// VLTunnelStatus returns JSON (statusJSON); free it with free().
//
//export VLTunnelStatus
func VLTunnelStatus() *C.char {
	b, _ := json.Marshal(T.status())
	return C.CString(string(b))
}

// VLTunnelLogout forgets the node key, so the next start asks to sign in again.
//
//export VLTunnelLogout
func VLTunnelLogout() {
	T.mu.Lock()
	srv := T.srv
	T.mu.Unlock()
	if srv != nil {
		if lc, err := srv.LocalClient(); err == nil {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			lc.Logout(ctx)
			cancel()
		}
	}
}

func main() {}
