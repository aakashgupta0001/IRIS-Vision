import time
import socketio


def make_client():
    sio = socketio.Client()
    state = {"received": False}

    @sio.event
    def connect():
        print("connected to server")

    @sio.on("detections")
    def on_detections(data):
        print("DETECTIONS:", data)
        state["received"] = True
        try:
            sio.disconnect()
        except Exception:
            pass

    @sio.event
    def disconnect():
        print("disconnected from server")

    return sio, state


if __name__ == "__main__":
    sio, state = make_client()
    url = "http://localhost:8000"

    # Try to connect with retries to allow server to start
    for attempt in range(6):
        try:
            sio.connect(url, wait_timeout=5)
            break
        except Exception as exc:
            print(f"connect attempt {attempt+1} failed: {exc}")
            time.sleep(1)
    else:
        print("Could not connect to server")
        raise SystemExit(1)

    # Wait up to 10 seconds for a detections event
    try:
        sio.wait(timeout=10)
    except Exception:
        pass

    if not state["received"]:
        print("No detections received in 10s")
        raise SystemExit(2)
    print("Smoke test succeeded")
