from concurrent.futures import Future
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from order_review import parcel_preview, parcel_preview_runtime
from order_review.case_repository import DecisionSource
from order_review.dimension_catalog import DEFAULT_DIMENSION_CATALOG_PATH, DimensionCatalog
from order_review.models import OrderDetailGroup, OrderSnapshot, Product
from order_review.package_plan import PackagePlanValidationError, SourceSnapshot
from order_review.package_workflow import PackagePlanWorkflow
from order_review.sqlite_case_repository import SqliteCaseRepository
from order_review.source_packing import plan_quality, plan_sources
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


def test_source_packing_prefers_separate_tracking_for_the_split_child():
    groups = {"A": Counter(TEA=24), "B": Counter(TEA=8), "C": Counter(TEA=8)}
    plan = plan_sources(groups, 18)
    assert plan == [{"A": {"TEA": 18}}, {"B": {"TEA": 8}, "C": {"TEA": 8}}, {"A": {"TEA": 6}}]
    assert plan_quality(plan) == (3, 1, 1, 0)
    assert plan_quality([{"A": {}}, {"A": {}, "B": {}}, {"C": {}}]) == (3, 1, 1, 1)


def test_source_packing_finds_one_cut_when_three_children_cannot_stay_whole():
    groups = {ref: Counter(COFFEE=size) for ref, size in zip("ABC", (16, 17, 17))}
    plan = plan_sources(groups, 30)
    assert plan_quality(plan) == (2, 1, 1, 2)
    assert [sum(Counter(items).total() for items in parcel.values()) for parcel in plan] == [30, 20]


def test_source_packing_respects_activity_scope_and_retains_same_code_children(order):
    code = "6980632720009"
    first = replace(order.products[0], merchant_code=code, quantity=30, spu_id="rg-7", sku_id="135801478")
    second = replace(first, quantity=10, platform_order_number="PLATFORM-2")
    snapshot = replace(order, products=[first, second])
    source = SourceSnapshot.from_order_snapshot(snapshot)
    request, _ = parcel_preview._request(snapshot, source)
    rules = json.loads(Path(DEFAULT_DIMENSION_CATALOG_PATH).read_text())["sourceAwareParcelRules"]
    catalog = DimensionCatalog.load()
    goods = Counter({code: 40})
    result = parcel_preview_runtime._source_aware_plan(request["sources"], goods, rules, catalog)
    assert result["sourcePackages"] == [{"PLATFORM-1": {code: 30}}, {"PLATFORM-2": {code: 10}}]
    assert not parcel_preview_runtime._better_source_plan(result, result["sourcePackages"], None, request["sources"])
    mixed = [{"PLATFORM-1": {code: 20}}, {"PLATFORM-1": {code: 10}, "PLATFORM-2": {code: 10}}]
    assert parcel_preview_runtime._better_source_plan(result, mixed, None, request["sources"])
    draft = parcel_preview._draft_from_packages(source, result["sourcePackages"], source_owned=True)
    assert [package.items[0].source_product_id for package in draft.packages] == [p.source_product_id for p in source.products]
    request["sources"][0]["lines"][0]["sku"] = "unconfirmed-activity"
    assert parcel_preview_runtime._source_aware_plan(request["sources"], goods, rules, catalog) is None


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


def scoped_purchase(spu, sku, quantities, *, baseline=None, fixed=None):
    sources = [
        {"source_ref": str(index), "lines": [{"spu": spu, "sku": sku, "items": items}]}
        for index, items in enumerate(quantities)
    ]
    goods = Counter()
    for items in quantities:
        goods.update(items)
    rules = json.loads(Path(DEFAULT_DIMENSION_CATALOG_PATH).read_text())["purchaseParcelPreferences"]
    return parcel_preview_runtime._purchase_plan(sources, goods, rules, DimensionCatalog.load(), fixed, baseline)


def test_mask_purchase_preferred_to_fewer_historical_parcels_only_for_confirmed_sku():
    code = "6977235921278"
    baseline = [{"0": {code: n}} for n in (6, 6, 4, 4)]
    plan = scoped_purchase("mmms0922", "135629453", [{code: 20}], baseline=baseline)
    assert plan["sourcePackages"] == [{"0": {code: 4}}] * 5
    assert scoped_purchase("rx-8", "134983662", [{code: 20}], baseline=baseline) is None
    assert scoped_purchase("mmms0922", "135629453", [{code: 3}, {code: 1}]) is None
    assert scoped_purchase("mmms0922", "135629453", [{code: 8, "extra": 1}]) is None
    same = scoped_purchase("mmms0922", "135629453", [{code: 20}], baseline=plan["sourcePackages"])
    assert same["status"] == "保留历史方案"


@pytest.mark.parametrize("quantity, expected", [(35, [20, 15]), (45, [25, 20])])
def test_jelly_balances_whole_portions_within_carton_limit(quantity, expected):
    code = "6980319670009"
    plan = scoped_purchase("kgosgd-26", "135766160", [{code: quantity}])
    assert [p[code] for p in plan["packages"]] == expected
    assert scoped_purchase("kgosgd-26", "135766160", [{code: 60}]) is None


def test_confirmed_bundle_requires_one_complete_purchase_from_one_source():
    goods = {"6979499760044": 3, "6980319670023": 3, "6979151090007": 3}
    assert scoped_purchase("kgoszhjj", "135766205", [goods])["packages"] == [goods]
    assert scoped_purchase("kgoszhjj", "135766205", [goods, goods]) is None
    assert scoped_purchase("kgoszhjj", "135766205", [dict(goods, extra=1)]) is None
    assert scoped_purchase("kgoszhjj", "135766205", [goods], fixed={"status": "完整方案"}) is None


def test_coffee_prefers_two_whole_children_per_parcel_to_three_and_one():
    groups = {ref: Counter(coffee=10) for ref in "ABCD"}
    plan = plan_sources(groups, 30, prefer_fewer_sources=True)
    assert sorted(map(len, plan)) == [2, 2]
    assert all(list(box.values()) == [{"coffee": 10}] * 2 for box in plan)
    baseline = [{ref: {"coffee": 10} for ref in "ABC"}, {"D": {"coffee": 10}}]
    candidate = parcel_preview_runtime._source_outcome(plan, "活动", 30)
    candidate["preferFewerSources"] = True
    assert parcel_preview_runtime._better_source_plan(candidate, baseline, None, [])


def test_partial_mixed_geometry_names_missing_item_without_an_adoptable_draft(order, monkeypatch, tmp_path):
    goods = Counter({"6979499760044": 3, "6980632720009": 1, "6979499760082": 1,
                     "6979499760099": 2, "6980319670016": 4, "kgosacc": 1})
    outcome = parcel_preview_runtime._mixed_carton_advice(goods, DimensionCatalog.load())
    assert outcome["missingCodes"] == ["kgosacc"] and "11 件" in outcome["reason"]
    products = [replace(order.products[0], merchant_code=code, quantity=n,
                        short_name="艾草锤" if code == "kgosacc" else code) for code, n in goods.items()]
    snapshot = replace(order, products=products)
    monkeypatch.setattr(parcel_preview, "installed_path", lambda: tmp_path)
    monkeypatch.setattr(parcel_preview.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(outcome)))
    preview = parcel_preview.calculate(snapshot, SourceSnapshot.from_order_snapshot(snapshot))
    assert preview.draft is None and preview.status == "验装参考"
    assert "缺少包装尺寸：艾草锤" in preview.detail


def test_preferred_preview_is_presented_before_executable_history(order):
    window = Mock()
    source = SourceSnapshot.from_order_snapshot(order)
    draft = parcel_preview._draft_from_packages(source, [{"COFFEE": 45}])
    window.package_workflow = SimpleNamespace(source_snapshot=source, draft=draft,
        freight_pending=False, direct_single_item_plan=None, selected_recommendation=None)
    window._compact_reliable_plan.return_value = draft.confirm(source)
    window._show_package_editor = False
    window._parcel_preview = parcel_preview.ParcelPreview("完整方案", "活动优先", draft)
    OrderReviewWindow._render_package_workspace(window, None)
    calls = [call[0] for call in window.method_calls]
    assert calls.index("_render_parcel_preview") < calls.index("_render_readonly_package_plan")
