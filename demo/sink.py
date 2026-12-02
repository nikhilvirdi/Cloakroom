"""A loopback-only SMTP sink so the demo can show exactly what an approved email contained.

It binds 127.0.0.1 and keeps every message it receives. The ``mail_sender`` pack server also
refuses any SMTP host that is not loopback, so nothing in the demo can reach the internet.
"""

from __future__ import annotations

import socketserver
import threading


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        sink: SmtpSink = self.server  # type: ignore[assignment]
        self.wfile.write(b"220 demo-sink\r\n")
        while line := self.rfile.readline():
            command = line.strip().upper()
            if command.startswith(b"DATA"):
                self.wfile.write(b"354 go ahead\r\n")
                body: list[bytes] = []
                while (chunk := self.rfile.readline()) and chunk != b".\r\n":
                    body.append(chunk)
                sink.messages.append(b"".join(body).decode("utf-8", "replace"))
                self.wfile.write(b"250 queued\r\n")
            elif command.startswith(b"QUIT"):
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


class SmtpSink(socketserver.ThreadingTCPServer):
    """Receives mail on 127.0.0.1 and keeps it in ``messages``."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.messages: list[str] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def close(self) -> None:
        self.shutdown()
        self.server_close()


if __name__ == "__main__":
    # Standalone: ``python demo/sink.py [port]`` prints every message the demo sends.
    import sys
    import time

    NL, CR = chr(10), chr(13)

    sink = SmtpSink(int(sys.argv[1]) if len(sys.argv) > 1 else 2525)
    print(
        f"Mail sink listening on 127.0.0.1:{sink.port} (loopback only). Ctrl+C to stop.", flush=True
    )
    shown = 0
    try:
        while True:
            for message in sink.messages[shown:]:
                print(NL + "--- mail received ---" + NL + message.replace(CR, ""), flush=True)
            shown = len(sink.messages)
            time.sleep(0.5)
    except KeyboardInterrupt:
        sink.close()
