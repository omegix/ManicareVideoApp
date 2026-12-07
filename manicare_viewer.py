#!/usr/bin/env python3
"""Native Linux viewer for the Manicare Salon Magnifying Pore Vacuum (23116).

Implements the Belon BK7252 UDP camera protocol used by com.manicare:
  - Camera IP: 192.168.1.1
  - Video control/stream: send b"*v" from UDP port 7070 -> 192.168.1.1:8090
  - Stop command: send b"*w" to 192.168.1.1:8090
"""

import argparse
import os
import socket
import sys
import threading
import time
from datetime import datetime

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

CAMERA_IP = "192.168.1.1"
CAMERA_VIDEO_PORT = 8090
LOCAL_VIDEO_PORT = 7070
CMD_START = b"\x2a\x76"  # "*v"
CMD_STOP = b"\x2a\x77"   # "*w"


class ManicareStreamClient:
    """Receives and reassembles MJPEG frames from the Manicare UDP stream."""

    def __init__(self, on_frame, on_status):
        self.on_frame = on_frame
        self.on_status = on_status
        self._stop_event = threading.Event()
        self._sock = None
        self._thread = None

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.sendto(CMD_STOP, (CAMERA_IP, CAMERA_VIDEO_PORT))
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass

    def _run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", LOCAL_VIDEO_PORT))
        except OSError as exc:
            self.on_status(f"Failed to bind UDP port {LOCAL_VIDEO_PORT}: {exc}")
            sock.close()
            return

        sock.settimeout(1.0)
        self._sock = sock

        frame_id_prev = None
        buf = bytearray()
        pkt_count = 0
        last_pkt_time = 0.0
        last_send_time = 0.0
        fps_count = 0
        fps_t0 = time.monotonic()
        current_fps = 0.0

        while not self._stop_event.is_set():
            now = time.monotonic()
            if (now - last_pkt_time > 1.5) and (now - last_send_time > 1.0):
                try:
                    sock.sendto(CMD_START, (CAMERA_IP, CAMERA_VIDEO_PORT))
                    last_send_time = now
                    self.on_status(
                        f"Waiting for Manicare-0413 ({CAMERA_IP}:{CAMERA_VIDEO_PORT})..."
                    )
                except OSError as exc:
                    self.on_status(f"Connect to Manicare Wi-Fi first ({exc})")
                    time.sleep(1.0)
                    continue

            try:
                pkt, _ = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break

            if len(pkt) < 5:
                continue

            last_pkt_time = time.monotonic()
            frame_id = pkt[0]
            is_end = pkt[1]
            total_pkts = pkt[2]

            if frame_id != frame_id_prev:
                buf = bytearray()
                pkt_count = 0
                frame_id_prev = frame_id

            if is_end == 1:
                if len(pkt) < 16:
                    continue
                buf.extend(pkt[4:-12])
                pkt_count += 1
                battery = pkt[-5]
                if pkt_count == total_pkts and buf.startswith(b"\xff\xd8"):
                    fps_count += 1
                    elapsed = last_pkt_time - fps_t0
                    if elapsed >= 1.0:
                        current_fps = fps_count / elapsed
                        fps_count = 0
                        fps_t0 = last_pkt_time
                    self.on_frame(bytes(buf), current_fps, battery)
                buf = bytearray()
                pkt_count = 0
                frame_id_prev = None
            else:
                buf.extend(pkt[4:])
                pkt_count += 1


class ManicareWindow(Gtk.Window):
    """GTK 3 window displaying the live camera stream with snapshot/rotate/mirror controls."""

    def __init__(self):
        super().__init__(title="Manicare Pore Vacuum Viewer")
        self.set_default_size(720, 760)

        self.latest_jpeg = None
        self.latest_pixbuf = None
        self.rotation_steps = 0
        self.mirror = False
        self._pending_frame = None
        self._frame_lock = threading.Lock()

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        vbox.set_border_width(6)
        self.add(vbox)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        vbox.pack_start(toolbar, False, False, 0)

        btn_snap = Gtk.Button(label="Save Snapshot")
        btn_snap.connect("clicked", self.on_snapshot)
        toolbar.pack_start(btn_snap, False, False, 0)

        btn_rotate = Gtk.Button(label="Rotate 90°")
        btn_rotate.connect("clicked", self.on_rotate)
        toolbar.pack_start(btn_rotate, False, False, 0)

        btn_mirror = Gtk.ToggleButton(label="Mirror")
        btn_mirror.connect("toggled", self.on_mirror)
        toolbar.pack_start(btn_mirror, False, False, 0)

        self.status_label = Gtk.Label(label="Starting...")
        self.status_label.set_xalign(1.0)
        toolbar.pack_end(self.status_label, True, True, 4)

        self.drawing_area = Gtk.DrawingArea()
        self.drawing_area.connect("draw", self.on_draw)
        vbox.pack_start(self.drawing_area, True, True, 0)

        self.client = ManicareStreamClient(self._on_frame_bg, self._on_status_bg)
        self.connect("destroy", self.on_destroy)
        self.client.start()

    def _on_status_bg(self, text):
        GLib.idle_add(self.status_label.set_text, text)

    def _on_frame_bg(self, jpeg_bytes, fps, battery):
        with self._frame_lock:
            is_new = self._pending_frame is None
            self._pending_frame = (jpeg_bytes, fps, battery)
        if is_new:
            GLib.idle_add(self._consume_frame)

    def _consume_frame(self):
        with self._frame_lock:
            item = self._pending_frame
            self._pending_frame = None
        if item is None:
            return False

        jpeg_bytes, fps, battery = item
        loader = GdkPixbuf.PixbufLoader.new_with_type("jpeg")
        try:
            loader.write(jpeg_bytes)
            loader.close()
            pixbuf = loader.get_pixbuf()
        except Exception:
            return False

        if pixbuf is not None:
            self.latest_jpeg = jpeg_bytes
            self.latest_pixbuf = pixbuf
            w, h = pixbuf.get_width(), pixbuf.get_height()
            self.status_label.set_text(
                f"Connected | {w}x{h} | {fps:.1f} FPS | Bat raw: {battery}"
            )
            self.drawing_area.queue_draw()
        return False

    def on_draw(self, widget, cr):
        alloc = widget.get_allocation()
        cr.set_source_rgb(0.08, 0.08, 0.08)
        cr.paint()

        if self.latest_pixbuf is None:
            return False

        pb = self.latest_pixbuf
        if self.rotation_steps:
            angles = [0, 90, 180, 270]
            pb = pb.rotate_simple(angles[self.rotation_steps % 4])
        if self.mirror:
            pb = pb.flip(True)

        pw, ph = pb.get_width(), pb.get_height()
        scale = min(alloc.width / pw, alloc.height / ph)
        nw = max(1, int(pw * scale))
        nh = max(1, int(ph * scale))
        scaled = pb.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
        x = (alloc.width - nw) // 2
        y = (alloc.height - nh) // 2
        Gdk.cairo_set_source_pixbuf(cr, scaled, x, y)
        cr.paint()
        return False

    def on_rotate(self, _btn):
        self.rotation_steps = (self.rotation_steps + 1) % 4
        self.drawing_area.queue_draw()

    def on_mirror(self, btn):
        self.mirror = btn.get_active()
        self.drawing_area.queue_draw()

    def on_snapshot(self, _btn):
        if not self.latest_jpeg:
            return
        pic_dir = os.path.expanduser("~/Pictures")
        target_dir = pic_dir if os.path.isdir(pic_dir) else os.path.expanduser("~")
        fname = f"manicare_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
        path = os.path.join(target_dir, fname)
        with open(path, "wb") as f:
            f.write(self.latest_jpeg)
        self.status_label.set_text(f"Saved {path}")

    def on_destroy(self, _win):
        self.client.stop()
        Gtk.main_quit()


def save_one_frame(out_path, timeout_s=8.0):
    """CLI helper: capture a single valid JPEG frame and exit."""
    done = threading.Event()
    result = {}

    def on_frame(jpeg_bytes, fps, battery):
        if "jpeg" not in result:
            result["jpeg"] = jpeg_bytes
            result["battery"] = battery
            done.set()

    client = ManicareStreamClient(on_frame, lambda msg: print(msg, flush=True))
    client.start()
    ok = done.wait(timeout_s)
    client.stop()
    if not ok:
        print("Timed out waiting for a frame.", file=sys.stderr)
        return 1
    with open(out_path, "wb") as f:
        f.write(result["jpeg"])
    print(f"Captured {len(result['jpeg'])} bytes -> {out_path} (battery raw={result['battery']})")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Manicare Pore Vacuum native viewer")
    parser.add_argument(
        "--save-one",
        metavar="PATH",
        help="Capture one JPEG frame to PATH and exit (headless test mode)",
    )
    args = parser.parse_args()

    if args.save_one:
        sys.exit(save_one_frame(args.save_one))

    win = ManicareWindow()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
