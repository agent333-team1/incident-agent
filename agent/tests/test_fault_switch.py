"""장애 스위치 서버(fault_switch.py) 시험. 진짜 flagd, 쿠버네티스 대신 가짜 창구로 돌린다."""

import asyncio
import unittest

from fastapi.testclient import TestClient

import fault_switch as fs

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeFlags:
    def __init__(self):
        self.variants = {f.flag: "off" for f in fs.FAULTS.values() if f.flag}

    def read(self) -> dict[str, str]:
        return dict(self.variants)

    def set(self, flag: str, variant: str) -> None:
        self.variants[flag] = variant


class FakeScale:
    def __init__(self):
        self.replicas = {f.deploy: 1 for f in fs.FAULTS.values() if f.deploy}

    def get(self, name: str) -> int:
        return self.replicas[name]

    def set(self, name: str, n: int) -> None:
        self.replicas[name] = n


def make(auto_off_sec: float = 600):
    flags, scale = FakeFlags(), FakeScale()
    board = fs.Switchboard(flags, scale, auto_off_sec=auto_off_sec)
    return TestClient(fs.create_app(board, token=TOKEN)), flags, scale


class FaultSwitchTest(unittest.TestCase):
    def test_twelve_faults(self):
        self.assertEqual(len(fs.FAULTS), 12)
        self.assertNotIn("normal", fs.FAULTS)

    def test_list(self):
        client, _, _ = make()
        r = client.get("/faults", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(len(body), 12)
        first = next(f for f in body if f["id"] == "payment-failure")
        self.assertEqual(first, {"id": "payment-failure", "name": "결제 실패", "active": False, "on_at": None})

    def test_token_required(self):
        client, _, _ = make()
        self.assertEqual(client.get("/faults").status_code, 401)
        self.assertEqual(client.get("/faults", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(client.post("/faults/ad-failure/on").status_code, 401)

    def test_flag_on_off(self):
        client, flags, _ = make()
        r = client.post("/faults/payment-failure/on", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["active"])
        self.assertTrue(r.json()["on_at"].endswith("Z"))
        self.assertEqual(flags.variants["paymentFailure"], "50%")
        listed = {f["id"]: f for f in client.get("/faults", headers=AUTH).json()}
        self.assertTrue(listed["payment-failure"]["active"])

        r = client.post("/faults/payment-failure/off", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["active"], False)
        self.assertTrue(r.json()["off_at"].endswith("Z"))
        self.assertEqual(flags.variants["paymentFailure"], "off")

    def test_scale_on_off(self):
        client, _, scale = make()
        client.post("/faults/db-down/on", headers=AUTH)
        self.assertEqual(scale.replicas["astronomy-db"], 0)
        client.post("/faults/db-down/off", headers=AUTH)
        self.assertEqual(scale.replicas["astronomy-db"], 1)

    def test_unknown_404(self):
        client, _, _ = make()
        self.assertEqual(client.post("/faults/normal/on", headers=AUTH).status_code, 404)
        self.assertEqual(client.post("/faults/nope/off", headers=AUTH).status_code, 404)

    def test_one_at_a_time_409(self):
        client, flags, _ = make()
        client.post("/faults/db-down/on", headers=AUTH)
        r = client.post("/faults/ad-failure/on", headers=AUTH)
        self.assertEqual(r.status_code, 409)
        self.assertIn("db-down", r.json()["detail"])
        self.assertEqual(flags.variants["adFailure"], "off")

    def test_same_on_twice_is_ok(self):
        client, _, _ = make()
        first = client.post("/faults/ad-failure/on", headers=AUTH).json()
        again = client.post("/faults/ad-failure/on", headers=AUTH)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["on_at"], first["on_at"])

    def test_active_seen_from_real_state(self):
        # 서버 밖에서 켠 장애도 켜진 것으로 보고, 다른 장애를 막는다
        client, flags, _ = make()
        flags.variants["cartFailure"] = "25%"
        listed = {f["id"]: f for f in client.get("/faults", headers=AUTH).json()}
        self.assertTrue(listed["cart-failure"]["active"])
        self.assertEqual(client.post("/faults/ad-failure/on", headers=AUTH).status_code, 409)

    def test_reset(self):
        client, flags, scale = make()
        flags.variants["adFailure"] = "on"
        scale.replicas["payment"] = 0
        r = client.post("/faults/reset", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"active": []})
        self.assertTrue(all(v == "off" for v in flags.variants.values()))
        self.assertTrue(all(n == 1 for n in scale.replicas.values()))

    def test_no_token_mode(self):
        board = fs.Switchboard(FakeFlags(), FakeScale())
        client = TestClient(fs.create_app(board, token=""))
        self.assertEqual(client.get("/faults").status_code, 200)
        self.assertEqual(client.post("/faults/ad-failure/on").status_code, 200)

    def test_health_without_token(self):
        client, _, _ = make()
        self.assertEqual(client.get("/healthz").status_code, 200)


class AutoOffTest(unittest.IsolatedAsyncioTestCase):
    async def test_auto_off(self):
        flags, scale = FakeFlags(), FakeScale()
        board = fs.Switchboard(flags, scale, auto_off_sec=0.05)
        await board.on("ad-failure")
        self.assertEqual(flags.variants["adFailure"], "on")
        await asyncio.sleep(0.2)
        self.assertEqual(flags.variants["adFailure"], "off")

    async def test_off_cancels_timer(self):
        flags, scale = FakeFlags(), FakeScale()
        board = fs.Switchboard(flags, scale, auto_off_sec=0.2)
        await board.on("ad-failure")
        await asyncio.sleep(0.12)
        await board.off("ad-failure")
        await board.on("cart-failure")
        await asyncio.sleep(0.12)
        # ad 타이머(0.2초)가 남아 있으면 이때 cart 까지 꺼 버린다. cart 는 아직 켜져 있어야 한다
        self.assertEqual(flags.variants["cartFailure"], "50%")
        await board.off("cart-failure")

    async def test_auto_off_retries_until_off(self):
        flags, scale = FakeFlags(), FakeScale()
        board = fs.Switchboard(flags, scale, auto_off_sec=0.05, retry_sec=0.05)
        await board.on("ad-failure")
        real, fails = flags.set, [2]

        def flaky(flag, variant):
            if fails[0]:
                fails[0] -= 1
                raise OSError("flagd 연결 거부")
            real(flag, variant)
        flags.set = flaky
        await asyncio.sleep(0.4)
        self.assertEqual(flags.variants["adFailure"], "off")
        self.assertNotIn("ad-failure", board.timers)

    async def test_manual_off_stops_retry(self):
        flags, scale = FakeFlags(), FakeScale()
        board = fs.Switchboard(flags, scale, auto_off_sec=0.05, retry_sec=0.1)
        await board.on("ad-failure")
        real = flags.set
        flags.set = lambda f, v: (_ for _ in ()).throw(OSError("down"))
        await asyncio.sleep(0.1)  # 자동 끄기가 한 번 실패하고 재시도를 기다리는 중
        flags.set = real
        await board.off("ad-failure")
        board.auto_off_sec = 60  # cart 는 자기 타이머로 꺼지지 않게
        await board.on("cart-failure")
        await asyncio.sleep(0.2)
        self.assertEqual(flags.variants["cartFailure"], "50%")  # 남은 재시도가 cart 를 건드리지 않는다
        await board.off("cart-failure")


class ResumeTest(unittest.IsolatedAsyncioTestCase):
    async def test_resume_restores_timer(self):
        flags, scale = FakeFlags(), FakeScale()
        flags.variants["adFailure"] = "on"  # 재시작 전에 켜 둔 장애
        board = fs.Switchboard(flags, scale, auto_off_sec=0.05)
        await board.resume()
        self.assertIn("ad-failure", board.timers)
        self.assertIsNotNone(board.on_at.get("ad-failure"))
        await asyncio.sleep(0.2)
        self.assertEqual(flags.variants["adFailure"], "off")

    async def test_resume_waits_for_flagd(self):
        flags, scale = FakeFlags(), FakeScale()
        flags.variants["adFailure"] = "on"
        real, fails = flags.read, [1]

        def flaky():
            if fails[0]:
                fails[0] -= 1
                raise OSError("flagd 연결 거부")
            return real()
        flags.read = flaky
        board = fs.Switchboard(flags, scale, auto_off_sec=60, retry_sec=0.05)
        await board.resume()
        self.assertIn("ad-failure", board.timers)
        board.timers["ad-failure"].cancel()

    def test_startup_runs_resume(self):
        flags, scale = FakeFlags(), FakeScale()
        scale.replicas["astronomy-db"] = 0  # 재시작 전에 켜 둔 db-down
        board = fs.Switchboard(flags, scale, auto_off_sec=60)
        with TestClient(fs.create_app(board, token=TOKEN)) as client:
            body = client.get("/faults", headers=AUTH).json()
            db = next(f for f in body if f["active"])
            self.assertIsNotNone(db["on_at"])
            self.assertIn(db["id"], board.timers)


if __name__ == "__main__":
    unittest.main()


class NotifyTest(unittest.IsolatedAsyncioTestCase):
    """장애를 켜면 router(POST /investigate)로 알림을 바로 보낸다 (#28)."""

    async def test_on_sends_alert_with_symptom_service(self):
        sent = []
        board = fs.Switchboard(FakeFlags(), FakeScale(), notify=lambda a: sent.append(a) or "run-7")
        r = await board.on("payment-failure")
        self.assertEqual(r["run_id"], "run-7")
        (alert,) = sent
        self.assertEqual(set(alert), {"source", "service", "rule", "value", "fired_at"})
        # 정답(payment)이 아니라 처음 증상이 보이는 서비스로 보낸다
        self.assertEqual(alert["service"], "checkout")
        self.assertEqual(alert["source"], "manual")
        self.assertNotIn("결제", alert["value"])
        await board.off("payment-failure")

    async def test_already_on_does_not_resend(self):
        sent = []
        board = fs.Switchboard(FakeFlags(), FakeScale(), notify=lambda a: sent.append(a) or "r")
        await board.on("ad-failure")
        await board.on("ad-failure")
        self.assertEqual(len(sent), 1)
        await board.off("ad-failure")

    async def test_notify_failure_still_turns_on(self):
        def boom(_):
            raise OSError("router 꺼짐")
        flags = FakeFlags()
        board = fs.Switchboard(flags, FakeScale(), notify=boom)
        r = await board.on("ad-failure")
        self.assertTrue(r["active"])
        self.assertIsNone(r["run_id"])
        self.assertEqual(flags.variants["adFailure"], "on")
        await board.off("ad-failure")

    def test_every_fault_has_symptom(self):
        self.assertTrue(all(f.symptom for f in fs.FAULTS.values()))
