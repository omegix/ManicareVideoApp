# Manicare Pore Vacuum Viewer

A lightweight native Linux (GTK 3) viewer for the **Manicare Salon Magnifying Pore Vacuum (model 23116)** Wi-Fi camera, written in Python with no Android emulator required.

It implements the UDP MJPEG streaming protocol used by the `com.manicare` Android app (`com.belon.camera.BKCameraClient`).

## Features

- Live camera feed over the device's local Wi-Fi hotspot
- **Save Snapshot** — saves raw JPEG frames to `~/Pictures/manicare_YYYYMMDD_HHMMSS.jpg` (falls back to `~/` if `~/Pictures` does not exist)
- **Rotate 90°** and **Mirror** display toggles
- Status bar showing resolution, live FPS, and raw battery value reported by the camera
- Headless single-frame capture mode (`--save-one PATH`) for scripting or testing

## Requirements

- Python 3
- PyGObject with GTK 3 and GdkPixbuf bindings (included by default on standard Ubuntu desktop)

On Debian/Ubuntu, if not already installed:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0
```

## Usage

1. Power on the Manicare device and connect your computer's Wi-Fi to its hotspot (`Manicare-XXXX`).
   > **Note:** The device's Wi-Fi network has no internet access. If your computer has only one Wi-Fi adapter, you will be offline until you reconnect to your normal Wi-Fi network.
2. Run the viewer:

```bash
python3 manicare_viewer.py
```

3. Use the toolbar buttons to **Save Snapshot**, **Rotate 90°**, or **Mirror** the feed.
4. Close the window when finished (this sends the stop command to the device) and switch your Wi-Fi back to your normal network.

### Headless single-frame capture

To capture a single JPEG frame and exit:

```bash
python3 manicare_viewer.py --save-one frame.jpg
```

## Protocol Notes

The device creates an open Wi-Fi access point, runs a DHCP server (gateway `192.168.1.1`), and streams JPEG frames over UDP:

- **Control & Video Stream:** Client binds local UDP port `7070` and sends `0x2a 0x76` (`*v`) to `192.168.1.1:8090` to start streaming, and `0x2a 0x77` (`*w`) to stop.
- **Packet Framing:**
  - `pkt[0]`: `frame_id`
  - `pkt[1]`: `is_end` (`1` on the final packet of a frame)
  - `pkt[2]`: `total_pkts` expected for the frame
  - Intermediate packets (`is_end != 1`): JPEG payload slice is `pkt[4:]`
  - Final packet (`is_end == 1`): JPEG payload slice is `pkt[4:-12]`, followed by a 12-byte trailer (`pkt[-5]` reports raw battery level)
  - When all `total_pkts` chunks arrive and start with the JPEG SOI marker (`0xFF 0xD8`), the frame is decoded and displayed.

## Troubleshooting

- **"Waiting for Manicare-0413 (192.168.1.1:8090)..."** — Check that the device is still powered on (it auto-sleeps when idle) and that your Wi-Fi is connected to the `Manicare-XXXX` SSID.
- **"Failed to bind UDP port 7070"** — Another instance of `manicare_viewer.py` (or another app) is already using UDP port `7070`.
- **No video frames received despite being connected** — If you have a strict host firewall (e.g., `ufw`), ensure UDP traffic from `192.168.1.1` to local port `7070` is allowed.
