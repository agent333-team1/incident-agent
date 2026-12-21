"""조사 목록 창구 (GET /investigations) 시험. 진짜 AI 없이 가짜 조사로 돌린다."""

import asyncio
import os
import unittest
from unittest import mock

import fake
import main
import schemas as s


async def until(check, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.01)


@mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""})
@mock.patch.object(fake, "DELAY", 0)
@mock.patch.object(fake, "MINUTE", 0)
class InvestigationsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main.investigations.clear()

    async def asyncTearDown(self):
        for found in main.investigations.values():
            found.task.cancel()

    async def test_empty(self):
        self.assertEqual(main.list_investigations(), [])

    async def test_alert_is_never_empty(self):
        # 조사가 막 시작돼 아직 이벤트가 없어도 화면이 alert.service 를 읽을 수 있어야 한다
        first = await main.start(s.StartRequest())
        self.assertEqual(main.list_investigations()[0].alert, fake.ALERT)
        main.find(first.run_id).task.cancel()

    async def test_status_follows_the_run(self):
        first = await main.start(s.StartRequest())
        found = main.find(first.run_id)
        await until(lambda: found.summary().status == "waiting_approval")

        item = main.list_investigations()[0]
        self.assertEqual(item.run_id, first.run_id)
        self.assertIsNotNone(item.alert)  # 알림을 비워 보내도 예시 알림이 채워진다
        self.assertIsNone(item.outcome)

        await main.approve(first.run_id, s.ApprovalRequest(round=1, decision="approved"))
        await until(lambda: found.finished)
        item = main.list_investigations()[0]
        self.assertEqual((item.status, item.outcome), ("finished", "recovered"))

    async def test_newest_first(self):
        first = await main.start(s.StartRequest())
        second = await main.start(s.StartRequest(fake="uncertain"))
        self.assertEqual([i.run_id for i in main.list_investigations()], [second.run_id, first.run_id])
        self.assertEqual(main.list_investigations()[0].status, "running")


if __name__ == "__main__":
    unittest.main()
