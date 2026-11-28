"""共用登记边界与通关补件办理测试。

覆盖：登记引用核验收拢、响应丢失重试、航次归属核对、航线停用后归属不漂移，
以及补件审核暂留 / 错件撤回 / 港口挂靠放行的冲突办理。
"""
from __future__ import annotations

import threading

from app.services.clearance import ClearanceService
from app.services.clearance_workflow import (
    CONCLUSION_EFFECTIVE_THEN_WITHDRAWN,
    CONCLUSION_WITHDRAWN_BEFORE_EFFECTIVE,
)
from app.services.port_call import PortCallService
from app.services.registration import boundary
from app.services.route import RouteService
from app.services.voyage import VoyageService
from app.store import store


def _voyage(**overrides):
    values = {"船舶编号": 3, "航线编号": 3, "计划离港": "2027-05-01"}
    values.update(overrides)
    entry, problem = VoyageService().create_entry(values)
    assert entry is not None, problem
    return entry


def _port_call(voyage_id: int, port: str = "上海港"):
    entry, problem = PortCallService().create_entry({
        "航次编号": voyage_id, "挂靠港口": port, "预计到港": "2027-05-02",
    })
    assert entry is not None, problem
    return entry


def _clearance(voyage_id: int, port: str = "上海港", **overrides):
    values = {"航次编号": voyage_id, "申报类型": "进出口", "申报港口": port}
    values.update(overrides)
    entry, problem = ClearanceService().create_entry(values)
    assert entry is not None, problem
    return entry


class TestSharedRegistrationBoundary:
    def test_voyage_success_returns_original_shape_and_receipt(self):
        service = VoyageService()
        entry, problem = service.create_entry({
            "船舶编号": 3, "航线编号": 3, "计划离港": "2027-06-01",
        })
        assert entry is not None and problem == []
        assert entry["status"] == "草稿"
        receipt = boundary.receipt_for("voyage", entry["id"])
        assert receipt is not None and receipt.accepted
        assert receipt.entry_id == entry["id"]
        assert [check.label for check in receipt.checks] == ["船舶", "航线", "租船合约"]

    def test_voyage_rejection_keeps_original_message_and_checked_reference(self):
        service = VoyageService()
        entry, problem = service.create_entry({
            "船舶编号": 1, "航线编号": 3, "计划离港": "2027-06-01",
        })
        assert entry is None
        assert problem == "创建航次失败：vessel 记录 1 状态为「草稿」，要求是 ['已确认']"

    def test_rejection_stops_at_failing_reference(self):
        outcome = boundary.register(
            module="voyage",
            entity="航次",
            values={"船舶编号": 1, "航线编号": 999, "计划离港": "2027-06-01"},
            required_fields=["船舶编号", "航线编号", "计划离港"],
            checks=[
                lambda: boundary.status_reference("vessel", "1", ["已确认"], "船舶"),
                lambda: boundary.status_reference("route", "999", ["已确认"], "航线"),
            ],
            persist=lambda: {"id": 999},
            failure_prefix="创建航次失败：",
            success_message="航次已登记",
        )
        assert not outcome.ok
        assert len(outcome.checks) == 1
        assert outcome.checks[0].label == "船舶"
        assert "航线" not in outcome.message

    def test_lost_response_retry_returns_same_registration(self):
        service = VoyageService()
        values = {
            "船舶编号": 3, "航线编号": 3, "计划离港": "2027-06-02",
            "request_id": "REQ-LOST-1",
        }
        before = len(store.rows("voyage"))
        first, _ = service.create_entry(dict(values))
        second, _ = service.create_entry(dict(values))
        assert first is not None and second is not None
        assert first["id"] == second["id"]
        assert len(store.rows("voyage")) == before + 1
        assert boundary.receipt_for("voyage", first["id"]).no == boundary.receipt_for(
            "voyage", second["id"]).no

    def test_clearance_rejection_keeps_original_message(self):
        service = ClearanceService()
        entry, problem = service.create_entry({
            "航次编号": 999, "申报类型": "进出口", "申报港口": "上海港",
        })
        assert entry is None
        assert problem == "申报登记失败：航次 999 不存在"

    def test_concurrent_voyage_and_clearance_share_boundary(self):
        results: dict[str, object] = {}
        barrier = threading.Barrier(2)

        def create_voyage():
            barrier.wait()
            results["voyage"] = VoyageService().create_entry({
                "船舶编号": 3, "航线编号": 3, "计划离港": "2027-06-03",
            })

        def create_clearance():
            barrier.wait()
            results["clearance"] = ClearanceService().create_entry({
                "航次编号": 3, "申报类型": "进出口", "申报港口": "上海港",
            })

        threads = [threading.Thread(target=create_voyage),
                   threading.Thread(target=create_clearance)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        voyage_entry, voyage_problem = results["voyage"]
        clearance_entry, clearance_problem = results["clearance"]
        assert voyage_entry is not None, voyage_problem
        assert clearance_entry is not None, clearance_problem

    def test_clearance_verifies_voyage_attribution(self):
        voyage = _voyage()
        clearance = _clearance(voyage["id"])
        view = ClearanceService().workflow_view(clearance["id"])
        attribution = view["航次归属"]
        voyage_receipt = boundary.receipt_for("voyage", voyage["id"])
        assert attribution["航次编号"] == str(voyage["id"])
        assert attribution["船舶编号"] == "3"
        assert attribution["航线编号"] == "3"
        assert attribution["航次登记回执号"] == voyage_receipt.no
        assert attribution["归属核验"].startswith("通过")

    def test_clearance_rejects_mismatched_voyage_receipt(self):
        voyage = _voyage()
        entry, problem = ClearanceService().create_entry({
            "航次编号": voyage["id"],
            "申报类型": "进出口",
            "申报港口": "上海港",
            "航次登记回执号": "YC-999999",
        })
        assert entry is None
        assert "登记回执" in problem and "不一致" in problem

    def test_route_disabled_after_registration_keeps_attribution(self):
        voyage = _voyage()
        clearance = _clearance(voyage["id"])
        RouteService().run_action(3, "停用航线")

        view = ClearanceService().workflow_view(clearance["id"])
        assert view["航次归属"]["登记时航线状态"] == "已确认"
        assert view["航次归属"]["归属核验"].startswith("通过")

        # 航线停用后不能再建新航次，但已受理申报的归属不受影响。
        entry, problem = VoyageService().create_entry({
            "船舶编号": 3, "航线编号": 3, "计划离港": "2027-06-04",
        })
        assert entry is None and "创建航次失败" in problem
        RouteService().run_action(3, "确认航线")

    def test_lost_clearance_response_retry_after_route_disabled(self):
        voyage = _voyage()
        values = {
            "航次编号": voyage["id"],
            "申报类型": "进出口",
            "申报港口": "上海港",
            "request_id": "REQ-CLEAR-LOST",
        }
        RouteService().run_action(3, "停用航线")
        before = len(store.rows("clearance"))
        first, _ = ClearanceService().create_entry(dict(values))
        second, _ = ClearanceService().create_entry(dict(values))
        RouteService().run_action(3, "确认航线")
        assert first is not None and second is not None
        assert first["id"] == second["id"]
        assert len(store.rows("clearance")) == before + 1
        attribution = ClearanceService().workflow_view(first["id"])["航次归属"]
        assert attribution["航次编号"] == str(voyage["id"])


class TestClearanceSupplementWorkflow:
    def _setup(self, port="上海港"):
        voyage = _voyage()
        port_call = _port_call(voyage["id"], port)
        PortCallService().run_action(port_call["id"], "确认挂靠")
        clearance = _clearance(voyage["id"], port)
        return voyage, port_call, clearance

    def test_supplement_stays_under_accepted_receipt(self):
        _, _, clearance = self._setup()
        receipt = boundary.receipt_for("clearance", clearance["id"])
        supplement, message = ClearanceService().submit_supplement(
            clearance["id"], {"证明材料": "上一港证明", "适用港口": "上一港"})
        assert supplement is not None, message
        assert supplement["原受理号"] == receipt.no
        assert supplement["申报单编号"] == clearance["id"]

    def test_held_review_blocks_departure_into_pending_release(self):
        _, port_call, clearance = self._setup()
        service = ClearanceService()
        supplement, _ = service.submit_supplement(
            clearance["id"], {"证明材料": "错件", "适用港口": "上一港"})
        reviewed, message = service.review_supplement(clearance["id"], supplement["id"])
        assert reviewed["状态"] == "审核已受理"
        assert reviewed["审核是否生效"] is False

        entry, message = PortCallService().run_action(port_call["id"], "申报离港")
        assert entry is None
        assert "待执行" in message
        assert store.find("port_call", port_call["id"])["status"] == "已确认"

        releases = service.workflow_view(clearance["id"])["放行申请"]
        assert releases and releases[-1]["状态"] == "待执行"
        assert releases[-1]["是否已受理"] == "否"

    def test_withdraw_before_effective_then_new_supplement_releases(self):
        _, port_call, clearance = self._setup()
        service = ClearanceService()
        supplement, _ = service.submit_supplement(
            clearance["id"], {"证明材料": "错件", "适用港口": "上一港"})
        service.review_supplement(clearance["id"], supplement["id"])

        # 撤回送到之前，码头先尝试申报离港，只能拿到待执行的原放行申请。
        entry, message = PortCallService().run_action(port_call["id"], "申报离港")
        assert entry is None and "待执行" in message
        first_release = service.workflow_view(clearance["id"])["放行申请"][-1]
        assert first_release["状态"] == "待执行"
        assert first_release["是否已受理"] == "否"

        withdrawn, message = service.withdraw_supplement(
            clearance["id"], supplement["id"], "材料属于上一港")
        assert withdrawn["状态"] == "已撤回"
        assert withdrawn["撤回结论"] == CONCLUSION_WITHDRAWN_BEFORE_EFFECTIVE

        entry, message = PortCallService().run_action(port_call["id"], "申报离港")
        assert entry is None
        assert "错件" in message

        new_supplement, _ = service.submit_supplement(
            clearance["id"], {"证明材料": "本港证明", "适用港口": "上海港"})
        assert new_supplement["原受理号"] == withdrawn["原受理号"]
        service.review_supplement(clearance["id"], new_supplement["id"])
        service.deliver_review(clearance["id"], new_supplement["id"])

        entry, message = PortCallService().run_action(port_call["id"], "申报离港")
        assert entry is not None, message
        assert store.find("port_call", port_call["id"])["status"] == "已离港"

        releases = service.workflow_view(clearance["id"])["放行申请"]
        assert releases[-1]["状态"] == "已放行"
        assert releases[-1]["原放行申请"] == first_release["受理号"]

    def test_withdraw_after_effective_reports_effective_then_withdrawn(self):
        _, port_call, clearance = self._setup("宁波港")
        service = ClearanceService()
        supplement, _ = service.submit_supplement(
            clearance["id"], {"证明材料": "错件", "适用港口": "宁波港"})
        service.review_supplement(clearance["id"], supplement["id"])
        service.deliver_review(clearance["id"], supplement["id"])
        withdrawn, _ = service.withdraw_supplement(
            clearance["id"], supplement["id"], "错件")
        assert withdrawn["撤回结论"] == CONCLUSION_EFFECTIVE_THEN_WITHDRAWN

        entry, _ = PortCallService().run_action(port_call["id"], "申报离港")
        assert entry is None
        releases = service.workflow_view(clearance["id"])["放行申请"]
        assert releases == [] or all(row["状态"] != "已放行" for row in releases)

    def test_duplicate_supplement_request_returns_same_row(self):
        _, _, clearance = self._setup()
        service = ClearanceService()
        values = {"证明材料": "本港证明", "适用港口": "上海港", "request_id": "SUP-1"}
        first, _ = service.submit_supplement(clearance["id"], dict(values))
        second, _ = service.submit_supplement(clearance["id"], dict(values))
        assert first["id"] == second["id"]
        assert len(service.workflow_view(clearance["id"])["补件"]) == 1
