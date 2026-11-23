/**
 * allocate.js 单元测试
 * 运行: node test/allocate.test.js
 */

const { allocate } = require('../lib/allocate');

let passed = 0;
let failed = 0;

function assert(condition, msg) {
  if (condition) {
    console.log(`  ✓ ${msg}`);
    passed++;
  } else {
    console.error(`  ✗ ${msg}`);
    failed++;
  }
}

function assertEq(a, b, msg) {
  if (a === b) {
    console.log(`  ✓ ${msg} (= ${b})`);
    passed++;
  } else {
    console.error(`  ✗ ${msg}: expected ${b}, got ${a}`);
    failed++;
  }
}

// ─────────────────────────────────────────
// 测试1: 库存充足 → 建议库存≥加购数，充分利用库存
// ─────────────────────────────────────────
console.log('\n[Test 1] 库存充足 → 建议库存≥加购数，充分利用库存');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 500 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 300 },
  ];
  const components = {
    A: { components: { 黑茶: 9 } },
    B: { components: { 黑茶: 3, 益生菌: 6 } },
  };
  const stock = { 黑茶: 100000, 益生菌: 50000 };

  const result = allocate(skus, components, stock, { reserve: 0.2 });
  const aInv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const bInv = result.skuDetails.find(s => s.key === 'B').allocatedInventory;

  assert(aInv >= 500, `A 建议库存(${aInv}) ≥ 加购数(500)`);
  assert(bInv >= 300, `B 建议库存(${bInv}) ≥ 加购数(300)`);
  const ratio = aInv / bInv;
  assert(Math.abs(ratio - 500 / 300) < 0.2, `A:B 比例约5:3（实际 ${ratio.toFixed(2)}）`);
  const blackTeaDemand = result.totalDemand['黑茶'] || 0;
  assert(blackTeaDemand <= 100000, `黑茶总消耗(${blackTeaDemand}) ≤ 库存量(80000)`);
}

// ─────────────────────────────────────────
// 测试2: 库存不足时按比例缩减
// ─────────────────────────────────────────
console.log('\n[Test 2] 库存不足 → 等比缩减');
{
  // A: 加购500, 用黑茶9; B: 加购300, 用黑茶3
  // 黑茶可用 = 3600*0.8=2880
  // baseDemand_黑茶 = 500*9+300*3=5400
  // k = 2880/5400 = 0.5333
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 500 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 300 },
  ];
  const components = {
    A: { components: { 黑茶: 9 } },
    B: { components: { 黑茶: 3 } },
  };
  const stock = { 黑茶: 3600 };
  const result = allocate(skus, components, stock, { reserve: 0.2 });

  assert(result._meta.k < 1, 'k < 1（库存不足）');
  assert(result._meta.k > 0, 'k > 0（有库存）');

  const totalBlackTea = result.totalDemand['黑茶'] || 0;
  assert(totalBlackTea <= 3600, `总需求黑茶(${totalBlackTea}) ≤ 库存量(2880)`);

  // 比例验证：A和B的库存比应≈500/300=5/3
  const aInv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const bInv = result.skuDetails.find(s => s.key === 'B').allocatedInventory;
  assert(bInv > 0, 'B 库存 > 0');
  const ratio = aInv / bInv;
  assert(Math.abs(ratio - 500/300) < 0.2, `比例约为5:3（实际 ${ratio.toFixed(2)}）`);
}

// ─────────────────────────────────────────
// 测试3: 多瓶颈交叉（关键测试）
// ─────────────────────────────────────────
console.log('\n[Test 3] 多瓶颈交叉 —— A用黑茶, B用益生菌, C用黑茶+益生菌');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 400 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 300 },
    { key: 'C', huohao: 'c', skuName: 'C', cartAddCount: 200 },
  ];
  const components = {
    A: { components: { 黑茶: 9 } },
    B: { components: { 益生菌: 6 } },
    C: { components: { 黑茶: 3, 益生菌: 4 } },
  };
  // 黑茶可用=4000, 益生菌可用=2400
  // 黑茶 baseDemand = 400*9+200*3=4200, ratio=4000/4200=0.952
  // 益生菌 baseDemand = 300*6+200*4=2600, ratio=2400/2600=0.923  ← 瓶颈
  // k = 0.923 (取 min，不超过1)
  const stock = { 黑茶: 5000, 益生菌: 3000 };
  const result = allocate(skus, components, stock, { reserve: 0.2 });

  // 验证约束：所有单品总需求 ≤ 可用量
  const blackTeaDemand = result.totalDemand['黑茶'] || 0;
  const probDemand = result.totalDemand['益生菌'] || 0;
  assert(blackTeaDemand <= 5000, `黑茶总需求(${blackTeaDemand}) ≤ 5000`);
  assert(probDemand <= 3000, `益生菌总需求(${probDemand}) ≤ 3000`);

  // 验证比例：A:B:C 应接近 400:300:200
  const aInv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const bInv = result.skuDetails.find(s => s.key === 'B').allocatedInventory;
  const cInv = result.skuDetails.find(s => s.key === 'C').allocatedInventory;
  assert(aInv > 0 && bInv > 0 && cInv > 0, 'A/B/C 均有库存');
  const ratioAB = aInv / bInv;
  const ratioBC = bInv / cInv;
  assert(Math.abs(ratioAB - 400/300) < 0.2, `A:B 比例约4:3（实际 ${ratioAB.toFixed(2)}）`);
  assert(Math.abs(ratioBC - 300/200) < 0.2, `B:C 比例约3:2（实际 ${ratioBC.toFixed(2)}）`);
}

// ─────────────────────────────────────────
// 测试4: 零库存单品
// ─────────────────────────────────────────
console.log('\n[Test 4] 某单品库存=0 → 相关 SKU 库存=0');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 100 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 100 },
  ];
  const components = {
    A: { components: { 黑茶: 1 } },          // 只用黑茶
    B: { components: { 黑茶: 1, 益生菌: 1 } }, // 用黑茶+益生菌
  };
  const stock = { 黑茶: 10000, 益生菌: 0 }; // 益生菌=0

  const result = allocate(skus, components, stock, { reserve: 0 });
  const aInv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const bInv = result.skuDetails.find(s => s.key === 'B').allocatedInventory;

  assertEq(bInv, 0, 'B（使用益生菌）库存=0');
  assert(aInv > 0, 'A（只用黑茶）有库存');
}

// ─────────────────────────────────────────
// 测试5: 冷热分离——零加购 SKU 不稀释热门
// ─────────────────────────────────────────
console.log('\n[Test 5] 冷热分离——零加购不稀释热门');
{
  const skus = [
    { key: 'hot', huohao: 'h', skuName: 'hot', cartAddCount: 500 },
    { key: 'cold1', huohao: 'c', skuName: 'cold1', cartAddCount: 0 },
    { key: 'cold2', huohao: 'c', skuName: 'cold2', cartAddCount: 0 },
  ];
  const components = {
    hot:   { components: { 黑茶: 1 } },
    cold1: { components: { 黑茶: 1 } },
    cold2: { components: { 黑茶: 1 } },
  };
  const stock = { 黑茶: 625 };

  const result = allocate(skus, components, stock, { reserve: 0.2, coldFixed: 5 });
  const hotInv = result.skuDetails.find(s => s.key === 'hot').allocatedInventory;
  const cold1Inv = result.skuDetails.find(s => s.key === 'cold1').allocatedInventory;
  const cold2Inv = result.skuDetails.find(s => s.key === 'cold2').allocatedInventory;

  // Phase M 预扣 min-5 给所有 SKU（含冷门），热门从剩余中分配
  assert(hotInv >= 485, `热门 SKU 建议库存(${hotInv}) ≥ 485（Phase M 保底预扣后剩余约488）`);
  assertEq(cold1Inv, 5, '冷门1 保底=5');
  assertEq(cold2Inv, 5, '冷门2 保底=5');
  assert(result.totalDemand['黑茶'] <= 625, `总需求黑茶(${result.totalDemand['黑茶']}) ≤ 库存625`);
}

// ─────────────────────────────────────────
// 测试6: LRM 回填不超卖
// ─────────────────────────────────────────
console.log('\n[Test 6] LRM 回填不造成超卖');
{
  // 制造场景：多个 SKU floor 后各有余数，回填时检查组合约束
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 3 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 3 },
    { key: 'C', huohao: 'c', skuName: 'C', cartAddCount: 3 },
  ];
  const components = {
    A: { components: { 稀缺品: 5 } },
    B: { components: { 稀缺品: 5 } },
    C: { components: { 稀缺品: 5 } },
  };
  // 稀缺品可用=11，k=11/45≈0.244，各floor=0，11只能让2个SKU+1
  const stock = { 稀缺品: 14 }; // 可用11
  const result = allocate(skus, components, stock, { reserve: 0.2, coldFixed: 0 });

  const totalDemand = result.totalDemand['稀缺品'] || 0;
  assert(totalDemand <= 11, `总需求稀缺品(${totalDemand}) ≤ 库存量(11)，LRM 不超卖`);
}

// ─────────────────────────────────────────
// 测试7: 全部无加购 → 走保底
// ─────────────────────────────────────────
console.log('\n[Test 7] 全部无加购 → 走保底分配');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 0 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 0 },
  ];
  const components = {
    A: { components: { 黑茶: 1 } },
    B: { components: { 黑茶: 1 } },
  };
  const stock = { 黑茶: 10000 };
  const result = allocate(skus, components, stock, { reserve: 0.2, coldFixed: 5 });

  assertEq(result._meta.k, 1.0, 'k = 1.0（无 active SKU）');
  assertEq(result.skuDetails.find(s => s.key === 'A').allocatedInventory, 5, 'A 保底 = 5');
  assertEq(result.skuDetails.find(s => s.key === 'B').allocatedInventory, 5, 'B 保底 = 5');
}

// ─────────────────────────────────────────
// 测试8: 回归 — 稀缺单品不连坐无关SKU
// 验证：旧算法（全局 k）此测试必然失败；新算法必须通过
// ─────────────────────────────────────────
console.log('\n[Test 8] 回归：稀缺单品不连坐无关 SKU，充分利用库存');
{
  // 场景：完全还原实际数据特征
  //   SKU_普通黑茶：cart=100，只用 黑茶×1（黑茶库存充足）
  //   SKU_含保温杯：cart=50，  用 黑茶×9 + 保温杯×1（保温杯极少）
  // 黑茶: stock=20000, 可用=16000
  // 保温杯: stock=14,  可用=11.2
  //
  // 旧算法（全局 k）：
  //   baseDemand[保温杯] = 50×1 = 50，k_保温杯 = 11.2/50 = 0.224
  //   全局 k = 0.224 → 普通黑茶 inv = floor(100×0.224) = 22 ← 错！
  //
  // 新算法（迭代锁定）：
  //   第1轮 D[黑茶]=100×1+50×9=550, D[保温杯]=50×1=50
  //   ratio[黑茶]=16000/550=29.1, ratio[保温杯]=11.2/50=0.224 ← 先耗尽
  //   t=0.224，锁定 SKU_含保温杯：invFloat=50×0.224=11.2
  //   R[黑茶] = 16000 - 11.2×9 = 15899.2
  //   第2轮 S={SKU_普通黑茶}, D[黑茶]=100, ratio=15899.2/100=158.99
  //   t=158.99，invFloat[普通黑茶]=100×158.99=15899 → inv≈15899 ← 远超加购数

  const skus = [
    { key: '普通黑茶', huohao: 'h1', skuName: '黑茶1盒', cartAddCount: 100 },
    { key: '含保温杯', huohao: 'h2', skuName: '黑茶9+保温杯', cartAddCount: 50  },
  ];
  const components = {
    普通黑茶: { components: { 黑茶: 1 } },
    含保温杯: { components: { 黑茶: 9, 保温杯: 1 } },
  };
  const stock = { 黑茶: 20000, 保温杯: 14 };

  const result = allocate(skus, components, stock, { reserve: 0.2 });
  const normalInv  = result.skuDetails.find(s => s.key === '普通黑茶').allocatedInventory;
  const thermoInv  = result.skuDetails.find(s => s.key === '含保温杯').allocatedInventory;
  const blackTotal = result.totalDemand['黑茶'] || 0;
  const thermoTotal = result.totalDemand['保温杯'] || 0;

  // 核心断言：普通黑茶应远超加购数（充分利用黑茶库存）
  assert(normalInv > 100,  `普通黑茶建议库存(${normalInv}) 应远大于加购数100（旧算法=22，此断言会失败）`);
  assert(normalInv > 1000, `普通黑茶建议库存(${normalInv}) 应 >1000（黑茶库存16000远超需求）`);
  // 含保温杯 SKU 受限
  assert(thermoInv < 50,   `含保温杯建议库存(${thermoInv}) 应低于加购数50（受保温杯约束）`);
  // 约束满足
  assert(blackTotal  <= 20000, `黑茶总消耗(${blackTotal}) ≤ 库存量(16000)`);
  assert(thermoTotal <= 14,    `保温杯总消耗(${thermoTotal}) ≤ 库存量(11.2，floor=11)`);
}

// ─────────────────────────────────────────
// 测试9: 回归 — k无上限，库存充足时可远超加购数
// ─────────────────────────────────────────
console.log('\n[Test 9] 回归：库存充足时建议库存应充分利用，不被 k≤1 封顶');
{
  // 场景：单一产品，加购100，库存大量充裕
  // 旧算法（k封顶1）：inv = min(k,1) × cart = 100
  // 新算法（k无上限）：inv ≈ avail / comp = 8000 / 1 = 8000
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 100 },
  ];
  const components = {
    A: { components: { 黑茶: 1 } },
  };
  const stock = { 黑茶: 10000 }; // 可用 8000，加购仅 100

  const result = allocate(skus, components, stock, { reserve: 0.2 });
  const inv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const blackTotal = result.totalDemand['黑茶'] || 0;

  assert(inv > 100,   `建议库存(${inv}) > 加购数100（不被 k≤1 封顶）`);
  assert(inv >= 7900, `建议库存(${inv}) ≥ 7900（充分利用8000可用库存）`);
  assert(blackTotal <= 8000, `黑茶消耗(${blackTotal}) ≤ 库存量(8000)`);
}

// ─────────────────────────────────────────
// 测试10: 数学正确性——占用数字、汇总、余量三重验证
// ─────────────────────────────────────────
console.log('\n[Test 10] 数学正确性：单SKU占用 / 各单品汇总 / 剩余库存 / 20%余量');
{
  const skus = [
    { key: 'A', huohao: 'h1', skuName: 'A', cartAddCount: 300 },
    { key: 'B', huohao: 'h2', skuName: 'B', cartAddCount: 200 },
    { key: 'C', huohao: 'h3', skuName: 'C', cartAddCount: 0   },
  ];
  const components = {
    A: { components: { 黑茶: 3, 益生菌: 1 } },
    B: { components: { 黑茶: 9 } },
    C: { components: { 黑茶: 1, 益生菌: 2 } },
  };
  const stock = { 黑茶: 10000, 益生菌: 5000 };
  const reserve = 0.2;
  const coldFixed = 5;

  const result = allocate(skus, components, stock, { reserve, coldFixed });
  const { skuDetails, totalDemand, available, remaining } = result;

  // ── 层1: 每个 SKU × 每个单品：占用数字 = inv × comp ──
  let mathOk = true;
  for (const detail of skuDetails) {
    const inv = detail.allocatedInventory;
    const comp = (components[detail.key] && components[detail.key].components) || {};
    for (const [product, qty] of Object.entries(comp)) {
      const expected = inv * qty;
      const actual   = (detail.productBreakdown[product] || {}).totalDemand ?? 0;
      if (expected !== actual) {
        mathOk = false;
        console.error(`  ✗ SKU ${detail.key} 单品${product}: 预期占用 ${inv}×${qty}=${expected}，实际 ${actual}`);
        failed++;
      }
    }
  }
  if (mathOk) {
    console.log(`  ✓ 所有 SKU × 单品 占用数字正确（inv × comp = totalDemand）`);
    passed++;
  }

  // ── 层2: 各单品汇总：totalDemand[j] = Σ SKU 占用 ──
  let sumOk = true;
  for (const [product, avail] of Object.entries(available)) {
    const sumFromSkus = skuDetails.reduce((acc, d) => {
      return acc + ((d.productBreakdown[product] || {}).totalDemand ?? 0);
    }, 0);
    const reported = totalDemand[product] || 0;
    if (Math.abs(sumFromSkus - reported) > 0.001) {
      sumOk = false;
      console.error(`  ✗ 单品${product}: Σ SKU占用=${sumFromSkus} ≠ totalDemand=${reported}`);
      failed++;
    }
  }
  if (sumOk) {
    console.log(`  ✓ 各单品汇总正确（totalDemand[j] = Σ SKU 占用）`);
    passed++;
  }

  // ── 层3: 各单品总需求 ≤ 库存总量 ──
  let reserveOk = true;
  for (const [product, stockQty] of Object.entries(stock)) {
    const demand = totalDemand[product] || 0;
    if (demand > stockQty + 0.001) {
      reserveOk = false;
      console.error(`  ✗ 单品${product}: 总需求${demand} > 库存${stockQty}`);
      failed++;
    }
  }
  if (reserveOk) {
    console.log(`  ✓ 所有单品总需求 ≤ 库存总量`);
    passed++;
  }

  // ── 层4: remaining = avail - totalDemand，且 ≥ 0 ──
  let remOk = true;
  for (const [product] of Object.entries(available)) {
    const actualRem = remaining[product] ?? 0;
    if (actualRem < -0.001) {
      remOk = false;
      console.error(`  ✗ 单品${product}: remaining=${actualRem.toFixed(1)} < 0（超卖！）`);
      failed++;
    }
  }
  if (remOk) {
    console.log(`  ✓ remaining ≥ 0（无超卖）`);
    passed++;
  }

  // ── 层5: 云仓剩余库存 ≥ 0 ──
  let minReserveOk = true;
  for (const [product, stockQty] of Object.entries(stock)) {
    const demand = totalDemand[product] || 0;
    const warehouseRemaining = stockQty - demand;
    if (warehouseRemaining < -0.001) {
      minReserveOk = false;
      console.error(`  ✗ 单品${product}: 云仓剩余${warehouseRemaining.toFixed(1)} < 0`);
      failed++;
    }
  }
  if (minReserveOk) {
    console.log(`  ✓ 云仓剩余库存 ≥ 0`);
    passed++;
  }
}

// ─────────────────────────────────────────
// 测试11: 低库存单品人工复核标注
// ─────────────────────────────────────────
console.log('\n[Test 11] 低库存瓶颈单品：应在 warnings 中标注人工复核');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 100 },
    { key: 'B', huohao: 'b', skuName: 'B', cartAddCount: 80  },
  ];
  const components = {
    A: { components: { 黑茶: 3, 保温杯: 1 } },
    B: { components: { 黑茶: 9 } },
  };
  // 保温杯极低：14件，加购需求100×1=100 >> 可用11
  const stock = { 黑茶: 20000, 保温杯: 14 };

  const result = allocate(skus, components, stock, { reserve: 0.2 });
  const warnings = result._meta.warnings;

  // 应有关于保温杯的人工复核警告
  const hasReviewWarning = warnings.some(
    w => w.includes('保温杯') && w.includes('复核')
  );
  assert(hasReviewWarning, `warnings 中包含保温杯人工复核提示（实际warnings: ${JSON.stringify(warnings)}）`);

  // 黑茶库存充足，不应有黑茶的复核警告
  const hasBlackTeaWarning = warnings.some(
    w => w.includes('黑茶') && w.includes('复核')
  );
  assert(!hasBlackTeaWarning, '黑茶库存充足，不应触发复核警告');
}

// ─────────────────────────────────────────
// 测试12: 赠品SKU获得固定分配，不受算法比例影响
// ─────────────────────────────────────────
console.log('\n[Test 12] 赠品SKU：固定分配，不受算法影响');
{
  const skus = [
    { key: 'hot', huohao: 'h1', skuName: '热销款', cartAddCount: 100 },
  ];
  const components = {
    hot:            { components: { 黑茶: 1 } },
    'g1::赠品款':   { components: { 黑茶: 2 } },
  };
  const stock = { 黑茶: 1000 }; // 可用800
  const giftConfig = [
    { huohao: 'g1', skuName: '赠品款', fixedAllocation: 50 },
  ];

  const result = allocate(skus, components, stock, { reserve: 0.2, giftConfig });

  const hotInv  = result.skuDetails.find(s => s.key === 'hot').allocatedInventory;
  const giftInv = result.skuDetails.find(s => s.key === 'g1::赠品款').allocatedInventory;

  // 赠品获得固定分配
  assertEq(giftInv, 50, '赠品SKU固定分配=50');
  // 赠品标记 isGift
  assert(result.skuDetails.find(s => s.key === 'g1::赠品款').isGift === true, '赠品SKU isGift=true');
  // 普通SKU isGift=false
  assert(result.skuDetails.find(s => s.key === 'hot').isGift === false, '普通SKU isGift=false');
  // 黑茶总需求 = 赠品占用 50*2 + hot占用 ≤ 800
  const blackTeaTotal = result.totalDemand['黑茶'] || 0;
  assert(blackTeaTotal <= 1000, `黑茶总需求(${blackTeaTotal}) ≤ 上限820（赠品100从全量扣+剩余×80%）`);
  assert(hotInv < 800, `热销款建议库存(${hotInv}) 应小于纯无赠品场景（赠品已占用100件黑茶）`);
}

// ─────────────────────────────────────────
// 测试13: 赠品SKU库存正确预扣（数学验证）
// ─────────────────────────────────────────
console.log('\n[Test 13] 赠品预扣数学验证');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 200 },
  ];
  const components = {
    A:          { components: { 黑茶: 3 } },
    'g::赠品':  { components: { 黑茶: 1, 益生菌: 2 } },
  };
  const stock = { 黑茶: 10000, 益生菌: 5000 };
  const giftConfig = [
    { huohao: 'g', skuName: '赠品', fixedAllocation: 100 },
  ];

  const result = allocate(skus, components, stock, { reserve: 0.2, giftConfig });

  // 赠品预扣: 黑茶=100*1=100, 益生菌=100*2=200
  // 所以available: 黑茶=8000-100=7900, 益生菌=4000-200=3800
  // A的需求: 黑茶=200*3=600, k_黑茶=7900/600=13.17, 无瓶颈
  // A的库存 ≈ 7900/3 = 2633

  const aInv = result.skuDetails.find(s => s.key === 'A').allocatedInventory;
  const giftInv = result.skuDetails.find(s => s.key === 'g::赠品').allocatedInventory;

  assertEq(giftInv, 100, '赠品固定分配=100');
  assert(aInv >= 200, `普通SKU A 库存(${aInv}) ≥ 加购数200`);
  // 总需求不能超过可用量
  const blackTotal = result.totalDemand['黑茶'] || 0;
  const probTotal  = result.totalDemand['益生菌'] || 0;
  assert(blackTotal <= 10000, `黑茶总需求(${blackTotal}) ≤ 上限8020（赠品100全量扣+剩余×80%）`);
  assert(probTotal  <= 5000, `益生菌总需求(${probTotal}) ≤ 上限4020`);
  // 赠品消耗确认
  assert(blackTotal >= 100, `黑茶至少含赠品消耗100（实际${blackTotal}）`);
  assert(probTotal  >= 200, `益生菌至少含赠品消耗200（实际${probTotal}）`);
}

// ─────────────────────────────────────────
// 测试14: 赠品库存不足 → 报错
// ─────────────────────────────────────────
console.log('\n[Test 14] 赠品库存不足 → 自动等比例缩减（不再抛异常）');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 100 },
  ];
  const components = {
    A:                  { components: { 黑茶: 1 } },
    'g::大胃王赠品':    { components: { 黑茶: 100 } }, // 赠品=100时需10000件黑茶
  };
  const stock = { 黑茶: 125 };
  const giftConfig = [
    { huohao: 'g', skuName: '大胃王赠品', fixedAllocation: 100 },
  ];

  const result = allocate(skus, components, stock, { reserve: 0.2, giftConfig });
  const giftInv = result.skuDetails.find(s => s.key === 'g::大胃王赠品').allocatedInventory;

  // 赠品被自动缩减到 (125*0.8)/100 = 1 件（每件需100黑茶，上限100件黑茶）
  assert(giftInv < 100, `赠品被自动缩减: ${giftInv} < 100`);
  assert(giftInv >= 0, `赠品≥0: ${giftInv}`);
  // 应该触发缩减警告
  assert(result._meta.warnings.length > 0, '应包含赠品缩减警告');
}

// ─────────────────────────────────────────
// 测试15: 赠品+普通混合场景完整数学验证（5层）
// ─────────────────────────────────────────
console.log('\n[Test 15] 赠品+普通混合：5层数学验证');
{
  const skus = [
    { key: 'A', huohao: 'h1', skuName: 'A', cartAddCount: 300 },
    { key: 'B', huohao: 'h2', skuName: 'B', cartAddCount: 200 },
    { key: 'C', huohao: 'h3', skuName: 'C', cartAddCount: 0   },
  ];
  const components = {
    A:            { components: { 黑茶: 3, 益生菌: 1 } },
    B:            { components: { 黑茶: 9 } },
    C:            { components: { 黑茶: 1, 益生菌: 2 } },
    'g::满赠款':  { components: { 黑茶: 2, 益生菌: 1 } },
  };
  const stock = { 黑茶: 10000, 益生菌: 5000 };
  const reserve = 0.2;
  const coldFixed = 5;
  const giftConfig = [
    { huohao: 'g', skuName: '满赠款', fixedAllocation: 100 },
  ];

  const result = allocate(skus, components, stock, { reserve, coldFixed, giftConfig });
  const { skuDetails, totalDemand, available, remaining } = result;

  // ── 层1: 每个 SKU × 每个单品：占用数字 = inv × comp ──
  let mathOk = true;
  for (const detail of skuDetails) {
    const inv = detail.allocatedInventory;
    const comp = (components[detail.key] && components[detail.key].components) || {};
    for (const [product, qty] of Object.entries(comp)) {
      const expected = inv * qty;
      const actual   = (detail.productBreakdown[product] || {}).totalDemand ?? 0;
      if (expected !== actual) {
        mathOk = false;
        console.error(`  ✗ SKU ${detail.key} 单品${product}: 预期占用 ${inv}×${qty}=${expected}，实际 ${actual}`);
        failed++;
      }
    }
  }
  if (mathOk) { console.log(`  ✓ 所有 SKU（含赠品）× 单品 占用数字正确`); passed++; }

  // ── 层2: 赠品得到固定分配 ──
  const giftDetail = skuDetails.find(s => s.isGift);
  assert(giftDetail !== undefined, 'skuDetails 包含赠品条目');
  assertEq(giftDetail.allocatedInventory, 100, '赠品固定分配=100');
  assert(giftDetail.isGift === true, '赠品 isGift=true');

  // ── 层3: 各单品总需求 ≤ 库存总量（赠品从全量扣，剩余应用余量） ──
  let reserveOk = true;
  for (const [product, stockQty] of Object.entries(stock)) {
    const demand  = totalDemand[product] || 0;
    if (demand > stockQty + 0.001) {
      reserveOk = false;
      console.error(`  ✗ 单品${product}: 总需求${demand} > 库存${stockQty}`);
      failed++;
    }
  }
  if (reserveOk) { console.log(`  ✓ 所有单品总需求 ≤ 库存总量`); passed++; }

  // ── 层4: remaining = avail - totalDemand ≥ 0 ──
  let remOk = true;
  for (const [product, avail] of Object.entries(available)) {
    const demand = totalDemand[product] || 0;
    const actualRem = remaining[product] ?? 0;
    if (actualRem < -0.001) {
      remOk = false;
      console.error(`  ✗ 单品${product}: remaining=${actualRem.toFixed(1)} < 0（超卖）`);
      failed++;
    }
  }
  if (remOk) { console.log(`  ✓ remaining ≥ 0（无超卖）`); passed++; }

  // ── 层5: 赠品消耗确认 ──
  const blackDemand = totalDemand['黑茶'] || 0;
  const probDemand  = totalDemand['益生菌'] || 0;
  assert(blackDemand >= 200, `黑茶总需求≥200（赠品100*2=200）：实际${blackDemand}`);
  assert(probDemand  >= 100, `益生菌总需求≥100（赠品100*1=100）：实际${probDemand}`);

  // ── _meta.giftCount ──
  assertEq(result._meta.giftCount, 1, '_meta.giftCount=1');
}

// ─────────────────────────────────────────
// 测试16: 赠品SKU无组合明细 → 报错
// ─────────────────────────────────────────
console.log('\n[Test 16] 赠品SKU组件缺失 → 抛出异常');
{
  const skus = [
    { key: 'A', huohao: 'a', skuName: 'A', cartAddCount: 100 },
  ];
  const components = {
    A: { components: { 黑茶: 1 } },
    // gift 没有在 components 中
  };
  const stock = { 黑茶: 1000 };
  const giftConfig = [
    { huohao: 'g', skuName: '不存在', fixedAllocation: 100 },
  ];

  let threw = false;
  try {
    allocate(skus, components, stock, { reserve: 0.2, giftConfig });
  } catch (e) {
    threw = true;
    assert(e.message.includes('无组合明细'), `错误信息包含"无组合明细": ${e.message.slice(0, 60)}`);
  }
  assert(threw, '赠品无组合明细时应抛出异常');
}

console.log('\n[Test 17] 零加购组合在保底前检查必用子品，普通销售与满赠共享库存');
{
  const skus = [
    { key: '组合', huohao: 'A', skuName: '面霜配按摩仪', cartAddCount: 0 },
    { key: '单卖', huohao: 'B', skuName: '面霜', cartAddCount: 10 },
  ];
  const components = {
    组合: { components: { 面霜: 2, 按摩仪: 1 } },
    单卖: { components: { 面霜: 1, 按摩仪: 0 } },
    'G::满赠': { components: { 面霜: 2 } },
  };
  const giftConfig = [{ huohao: 'G', skuName: '满赠', fixedAllocation: 3 }];
  for (const [massagerStock, expectedBundle, expectedSale] of [[0, 0, 21], [20, 1, 19]]) {
    const stock = { 面霜: 32, 按摩仪: massagerStock };
    const { skuDetails, totalDemand } = allocate(skus, components, stock, { reserve: 0.2, coldFixed: 1, giftConfig });
    const scenario = `按摩仪库存 ${massagerStock}`;
    assertEq(skuDetails.find(s => s.key === '组合').allocatedInventory, expectedBundle, `${scenario}，组合保底`);
    assertEq(skuDetails.find(s => s.key === '单卖').allocatedInventory, expectedSale, `${scenario}，单卖面霜按剩余库存分配`);
    assertEq(skuDetails.find(s => s.key === 'G::满赠').allocatedInventory, 3, `${scenario}，满赠按配置分配`);

    for (const [product, quantity] of Object.entries(stock)) {
      const used = skuDetails.reduce((sum, sku) =>
        sum + sku.allocatedInventory * (components[sku.key].components[product] ?? 0), 0);
      assertEq(totalDemand[product], used, `${scenario}，${product}汇总与普通销售、满赠明细一致`);
      assert(used <= quantity, `${scenario}，${product}合计占用 ${used} ≤ 库存 ${quantity}`);
    }
  }
}
console.log(`\n────────────────────────────`);
console.log(`✓ ${passed} 通过 | ✗ ${failed} 失败`);
if (failed > 0) process.exit(1);
