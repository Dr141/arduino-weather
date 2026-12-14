#!/usr/bin/env python3
"""
ESTAÇÃO METEOROLÓGICA INTELIGENTE — Servidor Web em Tempo Real + Modo Terminal (Zero dependências!)

Recursos:
  - Conecta e reconecta automaticamente ao Arduino Uno (/dev/ttyACM* ou /dev/ttyUSB*) a 115200 baud.
  - Serve o painel inteligente em http://127.0.0.1:8770 com gráficos ao vivo, conforto térmico,
    Modo Eco-Tela por presença (PIR), Modo Sentinela e exportação CSV.
  - Também possui modo Terminal (--cli) e teste rápido (--check).
"""

import argparse
import curses
import glob
import json
import os
import queue
import select
import sys
import termios
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent / "web"


def autodetect_port() -> str | None:
    ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    return ports[0] if ports else None


def open_serial(port: str) -> int:
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def parse_opt_float(val: str | None) -> float | None:
    if not val or val == "null":
        return None
    try:
        return float(val)
    except ValueError:
        return None


class WeatherBridge:
    def __init__(self, preferred_port: str | None = None) -> None:
        self.preferred_port = preferred_port
        self.fd: int | None = None
        self.active_port: str = ""
        self.lock = threading.Lock()
        self.running = True
        self.clients: list[queue.Queue[str]] = []

        self.state = {
            "connected": False,
            "port": "",
            "status": "WAITING",
            "temp": None,
            "hum": None,
            "heat": None,
            "dew": None,
            "pir": False,
            "motions": 0,
            "idleSec": 0,
            "armed": False,
            "alarm": False,
            "tempMax": 30.0,
            "ts": 0.0,
        }

    def start(self) -> None:
        threading.Thread(target=self._serial_loop, daemon=True).start()

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=30)
        with self.lock:
            self.clients.append(q)
            q.put_nowait(json.dumps(self.state))
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def _broadcast(self) -> None:
        payload = json.dumps(self.state)
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(payload)
                    except queue.Empty:
                        pass

    def send_command(self, cmd: str) -> bool:
        cmd = cmd.strip()
        if not cmd:
            return False
        with self.lock:
            if self.fd is None:
                return False
            try:
                os.write(self.fd, (cmd + "\n").encode("ascii", errors="ignore"))
                return True
            except OSError:
                return False

    def _parse_line(self, line: str) -> None:
        line = line.strip()
        if not line.startswith("@WEATHER "):
            return
        kv = {}
        for part in line[9:].split():
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k] = v
        try:
            self.state.update({
                "connected": True,
                "port": self.active_port,
                "status": kv.get("status", "UNKNOWN"),
                "temp": parse_opt_float(kv.get("temp")),
                "hum": parse_opt_float(kv.get("hum")),
                "heat": parse_opt_float(kv.get("heat")),
                "dew": parse_opt_float(kv.get("dew")),
                "pir": kv.get("pir", "0") == "1",
                "motions": int(kv.get("motions", 0)),
                "idleSec": int(kv.get("idleSec", 0)),
                "armed": kv.get("armed", "0") == "1",
                "alarm": kv.get("alarm", "0") == "1",
                "tempMax": float(kv.get("tempMax", 30.0)),
                "ts": time.time(),
            })
            self._broadcast()
        except ValueError:
            pass

    def _serial_loop(self) -> None:
        buf = b""
        while self.running:
            if self.fd is None:
                port = (
                    self.preferred_port
                    if (self.preferred_port and os.path.exists(self.preferred_port))
                    else autodetect_port()
                )
                if not port or not os.path.exists(port):
                    if self.state["connected"]:
                        self.state["connected"] = False
                        self._broadcast()
                    time.sleep(0.8)
                    continue
                try:
                    self.fd = open_serial(port)
                    self.active_port = port
                    buf = b""
                except OSError:
                    time.sleep(1.0)
                    continue

            try:
                r, _, _ = select.select([self.fd], [], [], 0.25)
                if r:
                    chunk = os.read(self.fd, 1024)
                    if not chunk:
                        raise OSError("EOF")
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        self._parse_line(raw.decode("utf-8", errors="ignore"))
            except OSError:
                with self.lock:
                    if self.fd is not None:
                        try:
                            os.close(self.fd)
                        except OSError:
                            pass
                        self.fd = None
                self.state["connected"] = False
                self._broadcast()
                time.sleep(0.8)


def make_handler(bridge: WeatherBridge):
    class WeatherHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                html = (WEB_DIR / "index.html").read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/api/stream":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                q = bridge.subscribe()
                try:
                    while True:
                        try:
                            data = q.get(timeout=2.0)
                            self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    bridge.unsubscribe(q)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if self.path == "/api/cmd":
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                try:
                    payload = json.loads(body.decode("utf-8"))
                    ok = bridge.send_command(str(payload.get("cmd", "")))
                except Exception:
                    ok = False
                resp = json.dumps({"ok": ok}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return WeatherHTTPHandler


def run_cli(stdscr: curses.window, bridge: WeatherBridge) -> None:
    curses.curs_set(0)
    stdscr.nodelay(True)
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_YELLOW, -1)
        curses.init_pair(2, curses.COLOR_CYAN, -1)
        curses.init_pair(3, curses.COLOR_GREEN, -1)
        curses.init_pair(4, curses.COLOR_RED, -1)

    while True:
        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (ord("a"), ord("A")):
            bridge.send_command("ARM 0" if bridge.state["armed"] else "ARM 1")
        elif key in (ord("c"), ord("C")):
            bridge.send_command("CLEAR")

        st = dict(bridge.state)
        stdscr.erase()
        try:
            stdscr.addstr(1, 3, "⛅ ESTAÇÃO METEOROLÓGICA INTELIGENTE (Arduino Uno)", curses.A_BOLD)
            stdscr.addstr(2, 3, f"Porta: {st['port'] or 'aguardando'} | DHT11: {st['status']}")
            t_str = f"{st['temp']:.1f} °C" if st["temp"] is not None else "--.- °C"
            h_str = f"{st['hum']:.0f} %" if st["hum"] is not None else "-- %"
            hi_str = f"{st['heat']:.1f} °C" if st["heat"] is not None else "--.- °C"
            dp_str = f"{st['dew']:.1f} °C" if st["dew"] is not None else "--.- °C"

            stdscr.addstr(4, 5, f"Temperatura : {t_str}", curses.color_pair(1) | curses.A_BOLD)
            stdscr.addstr(5, 5, f"Umidade     : {h_str}", curses.color_pair(2) | curses.A_BOLD)
            stdscr.addstr(6, 5, f"Sensação    : {hi_str}   (Orvalho: {dp_str})")
            pir_txt = "PRESENÇA DETECTADA!" if st["pir"] else f"Sem movimento ({st['idleSec']}s)"
            stdscr.addstr(
                8, 5,
                f"Sensor PIR  : {pir_txt} [Total: {st['motions']}]",
                curses.color_pair(3 if st["pir"] else 0) | curses.A_BOLD,
            )
            stdscr.addstr(
                9, 5,
                f"Sentinela   : {'ARMADO' if st['armed'] else 'DESARMADO'} {'[ALARME!]' if st['alarm'] else ''}",
                curses.color_pair(4 if st["alarm"] else 0),
            )
            stdscr.addstr(11, 3, "Atalhos: [A] Armar/Desarmar Sentinela  |  [C] Limpar Alarme  |  [Q] Sair")
        except curses.error:
            pass

        stdscr.refresh()
        time.sleep(0.1)


def run_check(bridge: WeatherBridge, timeout_s: float = 4.5) -> int:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if bridge.state["connected"] and bridge.state["ts"] > 0:
            st = bridge.state
            print(
                f"OK: Estacao conectada em {st['port']} | dht={st['status']} "
                f"temp={st['temp']}°C hum={st['hum']}% sensacao={st['heat']}°C pir={st['pir']}"
            )
            return 0
        time.sleep(0.1)
    print("ERRO: Sem telemetria @WEATHER recebida do Arduino.", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Painel da Estacao Meteorologica Inteligente")
    parser.add_argument("-p", "--port", help="Porta serial (ex: /dev/ttyACM0)")
    parser.add_argument("--host", default="127.0.0.1", help="Host HTTP local (padrao: 127.0.0.1)")
    parser.add_argument("--http-port", type=int, default=8770, help="Porta HTTP (padrao: 8770)")
    parser.add_argument("--no-browser", action="store_true", help="Nao abre o navegador automaticamente")
    parser.add_argument("--cli", action="store_true", help="Roda no modo terminal")
    parser.add_argument("--check", action="store_true", help="Testa recebimento de telemetria e sai")
    args = parser.parse_args()

    bridge = WeatherBridge(args.port)
    bridge.start()

    if args.check:
        return run_check(bridge)

    if args.cli:
        curses.wrapper(run_cli, bridge)
        return 0

    server = ThreadingHTTPServer((args.host, args.http_port), make_handler(bridge))
    url = f"http://{args.host}:{args.http_port}"
    print(f"⛅ ESTAÇÃO METEOROLÓGICA INTELIGENTE ativa em: {url}")
    print("  (Pressione Ctrl+C para encerrar)")

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando Estação Meteorológica...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
