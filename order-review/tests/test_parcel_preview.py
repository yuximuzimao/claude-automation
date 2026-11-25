from concurrent.futures import Future
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from order_review import parcel_preview, parcel_preview_runtime
from order_review.case_repository import DecisionSource
from order_review.dimension_catalog import DimensionCatalog
from order_review.models import OrderDetailGroup, OrderSnapshot, Product
from order_review.package_plan import PackagePlanValidationError, SourceSnapshot
from order_review.package_workflow import PackagePlanWorkflow
from order_review.sqlite_case_repository import SqliteCaseRepository
from order_review.ui import OrderReviewWindow


@pytest.fixture
def order():
    return OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-1",
        products=[
            Product("美式", "美式", "美式", 45, merchant_code="COFFEE",
                    spu_id="coffee", sku_id="123", platform_order_number="PLATFORM-1"),
        ],
        raw_attributes={"userid": "shop-1", "source": "hyk2"},
        raw_lines=["快递模板：测试", "留言：", "2026-11-23 23:59:00",
                   "已付款：", "2026-11-24 00:01:00", "收件人"],
    )


def test_request_omits_order_date_and_shop_and_keeps_platform_sources(order):
    another = replace(order.products[0], platform_order_number="PLATFORM-2")
    order = replace(order, products=[order.products[0], another])
    request, unconfirmed = parcel_preview._request(order, SourceSnapshot.from_order_snapshot(order))
    assert unconfirmed
    assert [entry["source_ref"] for entry in request["sources"]] == ["PLATFORM-1", "PLATFORM-2"]
    assert set(request) == {"sources"}


@pytest.mark.parametrize("change, reason", [
    ({"raw_lines": ["运输方式：物流"]}, "发货方式"),
    ({"raw_lines": ["留言：请分寄"]}, "备注或留言"),
    ({"has_suite_action": True}, "套件"),
    ({"raw_attributes": {"userid": "shop-1", "source": "sys"}}, "系统来源"),
])
def test_unsafe_or_incomplete_snapshot_stays_manual(order, change, reason):
    order = replace(order, **change)
    result = parcel_preview.calculate(order, SourceSnapshot.from_order_snapshot(order))
    assert result.draft is None
    assert reason in result.detail


def test_cinnamon_coffee_falls_back_to_physical_packing_without_sales_fields(order):
    code = "6980632720009"
    item = replace(order.products[0], merchant_code=code, quantity=50, spu_id="", sku_id="")
    order = replace(order, products=[item], raw_attributes={}, raw_lines=(), groups=[
        OrderDetailGroup(0, "1", raw_lines=("下单时间：2026-11-22",)),
        OrderDetailGroup(1, "2", raw_lines=("下单时间：2026-11-23",)),
    ])
    request, _ = parcel_preview._request(order, SourceSnapshot.from_order_snapshot(order))
    assert request["sources"][0]["lines"] == [{"spu": "", "sku": "", "items": {code: 50}}]
    result = parcel_preview_runtime._ordinary_geometry({code: 50}, DimensionCatalog.load())
    assert result["packages"] == [{code: 25}, {code: 25}]
    assert result["装箱依据"] == [{"箱型": "咖啡二十四盒装"}] * 2


def test_cinnamon_and_coconut_coffee_share_carton_spec_without_losing_source(order):
    cinnamon, coconut = "6980632720009", "6980319670030"
    first = replace(order.products[0], merchant_code=cinnamon, quantity=30)
    second = replace(order.products[0], merchant_code=coconut, quantity=20, platform_order_number="PLATFORM-2")
    source = SourceSnapshot.from_order_snapshot(replace(order, products=[first, second]))
    result = parcel_preview_runtime._ordinary_geometry({cinnamon: 30, coconut: 20}, DimensionCatalog.load())
    assert result["packages"] == [{cinnamon: 25}, {cinnamon: 5, coconut: 20}]
    assert result["装箱依据"] == [{"箱型": "咖啡二十四盒装"}] * 2
    draft = parcel_preview._draft_from_packages(source, result["packages"])
    assert [tuple((item.source_product_id, item.quantity) for item in package.items) for package in draft.packages] == [
        ((source.products[0].source_product_id, 25),),
        ((source.products[0].source_product_id, 5), (source.products[1].source_product_id, 20)),
    ]
    sources = [
        {"source_ref": "PLATFORM-1", "lines": [{"items": {cinnamon: 30}}]},
        {"source_ref": "PLATFORM-2", "lines": [{"items": {coconut: 20}}]},
    ]
    preserved = parcel_preview_runtime._ordinary_geometry(
        {cinnamon: 30, coconut: 20}, DimensionCatalog.load(), sources,
    )
    assert preserved["packages"] == [{cinnamon: 30}, {coconut: 20}]
    assert preserved["装箱依据"][0] == {"箱型": "咖啡二十四盒装"}


def test_allocations_must_match_the_order_and_preserve_product_references(order):
    another = replace(order.products[0], quantity=5, platform_order_number="PLATFORM-2")
    source = SourceSnapshot.from_order_snapshot(replace(order, products=[order.products[0], another]))
    with pytest.raises(PackagePlanValidationError, match="数量与原单"):
        parcel_preview._draft_from_packages(source, [{"COFFEE": 49}])
    with pytest.raises(PackagePlanValidationError, match="需人工确认每包来源"):
        parcel_preview._draft_from_packages(source, [{"COFFEE": 25}, {"COFFEE": 25}])
    draft = parcel_preview._draft_from_packages(source, [{"COFFEE": 50}])
    assert {line.source_product_id: line.quantity for line in draft.packages[0].items} == {
        product.source_product_id: product.quantity for product in source.products
    }


def test_preview_adoption_saves_on_explicit_confirmation(order, tmp_path, monkeypatch):
    monkeypatch.setattr(parcel_preview, "installed_path", lambda: tmp_path)
    output = {"status": "完整方案", "basis": "实发", "packages": [{"COFFEE": 22}, {"COFFEE": 23}]}

    def predict(command, **kwargs):
        assert "--predict" in command
        assert set(json.loads(kwargs["input"])) == {"sources"}
        return SimpleNamespace(stdout=json.dumps(output))

    monkeypatch.setattr(parcel_preview.subprocess, "run", predict)
    repo = SqliteCaseRepository.import_copy(tmp_path / "store", [])
    workflow = PackagePlanWorkflow(repository=repo)
    workflow.load_order(order)
    source = workflow.source_snapshot
    preview = parcel_preview.calculate(order, source)
    assert preview.parcel_unconfirmed and preview.draft is not None
    assert workflow.draft is None
    workflow.adopt_parcel_preview(preview.draft, version=20261124)
    assert not repo.read_snapshot().cases
    assert not workflow.auto_adopted_recommendation

    product_id = source.products[0].source_product_id
    workflow.set_quantity("package-1", product_id, 21)
    workflow.set_quantity("package-2", product_id, 24)
    saved = workflow.confirm()
    stored = SqliteCaseRepository(repo.directory).read_snapshot().cases
    assert stored == (saved,)
    assert saved.decision.source == DecisionSource.RECOMMENDED_MODIFIED
    assert saved.decision.recommendation_algorithm_version == 20261124
    assert [package.items[0].quantity for package in saved.package_plan.packages] == [21, 24]


def test_async_result_from_another_refresh_cannot_change_current_order(order):
    window = object.__new__(OrderReviewWindow)
    old = SourceSnapshot.from_order_snapshot(order)
    current = SourceSnapshot.from_order_snapshot(order)
    window.package_workflow = SimpleNamespace(source_snapshot=current)
    window._parcel_preview = None
    window._parcel_future = Future()
    window._parcel_future.set_result(parcel_preview.ParcelPreview("完整方案", "旧结果"))
    window._poll_parcel_preview(old)
    assert window._parcel_preview is None
    assert window.package_workflow.source_snapshot is current
