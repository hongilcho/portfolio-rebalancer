import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { fileURLToPath } from 'node:url';

import {
  readInitialViewMode,
  rememberViewMode,
  readInitialOverviewCrypto,
  rememberOverviewCrypto,
  classifyDriftAction,
  summarizeTaxAdvantagedLimits,
  resolvePriorityBuyTarget,
  partitionHoldingsForCalmView,
  computeTargetEquilibriumQuantity,
} from '../src/utils/calmMetrics.js';

function createMemoryStorage(seed = {}) {
  const map = new Map(Object.entries(seed));
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)); },
    removeItem: (k) => { map.delete(k); },
  };
}

test('[P0-1 & P1-7] view mode defaults to calm and overview crypto defaults to OFF while remembering explicit user choice', () => {
  const storage = createMemoryStorage();
  assert.equal(readInitialViewMode(storage), 'calm');
  rememberViewMode('detailed', storage);
  assert.equal(readInitialViewMode(storage), 'detailed');
  rememberViewMode('calm', storage);
  assert.equal(readInitialViewMode(storage), 'calm');

  assert.equal(readInitialOverviewCrypto(storage), false);
  rememberOverviewCrypto(true, storage);
  assert.equal(readInitialOverviewCrypto(storage), true);
  rememberOverviewCrypto(false, storage);
  assert.equal(readInitialOverviewCrypto(storage), false);
});

test('[P0-4] drift classification uses ±2.0%p balanced threshold and action-oriented statuses', () => {
  assert.equal(classifyDriftAction(-3.4).status, 'under');
  assert.equal(classifyDriftAction(-2.0).status, 'balanced');
  assert.equal(classifyDriftAction(0).status, 'balanced');
  assert.equal(classifyDriftAction(1.95).status, 'balanced');
  assert.equal(classifyDriftAction(2.5).status, 'over');
  assert.equal(classifyDriftAction(null).status, 'unknown');
});

test('[P0-2] tax-advantaged limits aggregate ISA, pension, and IRP progress accurately', () => {
  const summary = summarizeTaxAdvantagedLimits([
    { id: '1', account_type: 'ISA', account_alias: '중개형 ISA', principal_val: 10000000, annual_limit: 20000000, annual_limit_pct: 0.5 },
    { id: '2', account_type: '연금저축', account_alias: '연금저축1', principal_val: 6000000, annual_limit: 6000000, annual_limit_pct: 1.0, is_limit_exhausted: true },
    { id: '3', account_type: 'IRP', account_alias: '개인형 IRP', principal_val: 1500000, annual_limit: 3000000, annual_limit_pct: 0.5 },
    { id: '4', account_type: 'CMA', account_alias: '유동성 CMA', principal_val: 5000000, annual_limit: 0 },
  ]);
  assert.equal(summary.hasTaxAccounts, true);
  assert.deepEqual(summary.items.map((i) => i.label), ['ISA', '연금저축', 'IRP']);
  assert.equal(summary.totalLimitKrw, 29000000);
  assert.equal(summary.totalCappedPaidKrw, 17500000);
  assert.equal(summary.remainingTotalKrw, 11500000);
  assert.ok(Math.abs(summary.overallPct - (17500000 / 29000000) * 100) < 0.01);
});

test('[P0-2] tax-advantaged limits prefer current_year_deposit over cumulative principal_val after year rollover', () => {
  const summary = summarizeTaxAdvantagedLimits([
    {
      id: '1',
      account_type: 'ISA',
      account_alias: '중개형 ISA',
      principal_val: 20000000,
      current_year_deposit: 0,
      annual_limit: 20000000,
      annual_limit_pct: 0,
      is_limit_exhausted: false,
      limit_year: 2027,
    },
    {
      id: '2',
      account_type: '연금저축계좌',
      account_alias: '연금저축',
      principal_val: 6000000,
      current_year_deposit: 0,
      annual_limit: 15000000,
      annual_limit_pct: 0,
      is_limit_exhausted: false,
      limit_year: 2027,
    },
    {
      id: '3',
      account_type: 'IRP',
      account_alias: 'IRP',
      principal_val: 3000000,
      current_year_deposit: 0,
      annual_limit: 3000000,
      annual_limit_pct: 0,
      is_limit_exhausted: false,
      limit_year: 2027,
    },
  ]);
  assert.equal(summary.totalPrincipalKrw, 29000000);
  assert.equal(summary.totalDepositedTaxKrw, 0);
  assert.equal(summary.totalCappedPaidKrw, 0);
  assert.equal(summary.overallPct, 0);
  assert.equal(summary.remainingTotalKrw, 38000000);
  assert.equal(summary.items.every((item) => item.exhausted === false), true);
});

test('[P0-2] priority buy target finds most negative diff_krw group and buyable core tickers', () => {
  const priority = resolvePriorityBuyTarget({
    allocation: {
      mode: 'GROUPS',
      total_value: 100000000,
      groups: [
        {
          group_id: 'equity',
          name: '주식',
          eval_amount: 63000000,
          weight_pct: 63.0,
          target_weight_pct: 60.0,
          drift_pct: 3.0,
          members: [{ asset_id: 'vt', name: 'VT', allow_buy: true }],
        },
        {
          group_id: 'us_bond',
          name: '미국채권',
          eval_amount: 26500000,
          weight_pct: 26.5,
          target_weight_pct: 30.0,
          drift_pct: -3.5,
          members: [
            { asset_id: 'b10', name: 'ACE 미국10년국채액티브', allow_buy: true },
            { asset_id: 'b30', name: 'ACE 미국30년국채액티브', allow_buy: false },
          ],
        },
        {
          group_id: 'gold',
          name: '금(대체투자)',
          eval_amount: 9500000,
          weight_pct: 9.5,
          target_weight_pct: 10.0,
          drift_pct: -0.5,
          members: [{ asset_id: 'gold', name: 'KRX 금현물', allow_buy: true }],
        },
      ],
    },
  });
  assert.equal(priority.hasShortfall, true);
  assert.equal(priority.primary.name, '미국채권');
  assert.equal(priority.primary.shortfallKrw, 3500000);
  assert.deepEqual(priority.primary.buyableNames, ['ACE 미국10년국채액티브']);
});

test('[방안 B] target-weight equilibrium quantity reflects portfolio allocation shortfall, balance, and overweight hold', () => {
  const allocation = {
    mode: 'GROUPS',
    total_value: 95000000,
    groups: [
      {
        group_id: 'equity',
        name: '주식',
        eval_amount: 59000000,
        weight_pct: 62.1,
        target_weight_pct: 60.0,
        drift_pct: 2.1,
        members: [{ asset_id: 'vt', name: 'VT', eval_amount: 59000000, allow_buy: true }],
      },
      {
        group_id: 'us_bond',
        name: '미국채권',
        eval_amount: 24000000,
        weight_pct: 25.3,
        target_weight_pct: 30.0,
        drift_pct: -4.7,
        members: [
          { asset_id: 'b10', name: 'ACE 미국10년국채액티브', eval_amount: 14000000, allow_buy: true },
          { asset_id: 'b30', name: 'ACE 미국30년국채액티브', eval_amount: 10000000, allow_buy: false },
        ],
      },
      {
        group_id: 'gold',
        name: '금(대체투자)',
        eval_amount: 9000000,
        weight_pct: 9.5,
        target_weight_pct: 10.0,
        drift_pct: -0.5,
        members: [{ asset_id: 'gold', name: 'KRX 금현물', eval_amount: 9000000, allow_buy: true }],
      },
    ],
  };

  // Underweight bond: target 28.5M vs current 24M => +4.5M gap / 12,110 KRW = +372 shares (1,156 -> 1,528)
  const bondEq = computeTargetEquilibriumQuantity(
    { asset_id: 'b10', quantity: 1156, eval_amount: 14000000, current_price: 12110, allocation_group_id: 'us_bond' },
    { allocation }
  );
  assert.equal(bondEq.action.status, 'under');
  assert.equal(bondEq.equilibriumQty, 1528);
  assert.equal(bondEq.deltaQty, 372);
  assert.equal(bondEq.gapKrw, 4500000);

  // Overweight equity: target 57M vs current 59M => -2M gap / 702,380 KRW => equilibrium ~81 shares, hold buying
  const vtEq = computeTargetEquilibriumQuantity(
    { asset_id: 'vt', quantity: 84, eval_amount: 59000000, current_price: 702380, allocation_group_id: 'equity' },
    { allocation }
  );
  assert.equal(vtEq.action.status, 'over');
  assert.equal(vtEq.equilibriumQty, 81);
  assert.equal(vtEq.progressPct, 100);

  // Balanced gold: target 9.5M vs current 9.0M => +0.5M gap / 360,000 KRW => equilibrium ~26g
  const goldEq = computeTargetEquilibriumQuantity(
    { asset_id: 'gold', quantity: 25, eval_amount: 9000000, current_price: 360000, allocation_group_id: 'gold' },
    { allocation }
  );
  assert.equal(goldEq.action.status, 'balanced');
  assert.equal(goldEq.equilibriumQty, 26);
  assert.equal(goldEq.deltaQty, 1);
});

test('[P0-3] holdings partitioning splits buyable core assets, legacy diluting assets, and deposits', () => {
  const { coreAssets, legacyAssets, depositAssets } = partitionHoldingsForCalmView(
    [
      { asset_id: '1', name: 'VT', allocation_trade_status: '매수 가능' },
      { asset_id: '2', name: 'ACE 미국10년국채액티브', allocation_trade_status: '매수 가능' },
      { asset_id: '3', name: 'ACE 미국30년국채액티브', allocation_trade_status: '기존 보유' },
      { asset_id: '4', name: '정기예금 1호', is_deposit: true },
    ],
    true
  );
  assert.deepEqual(coreAssets.map((a) => a.name), ['VT', 'ACE 미국10년국채액티브']);
  assert.deepEqual(legacyAssets.map((a) => a.name), ['ACE 미국30년국채액티브']);
  assert.deepEqual(depositAssets.map((a) => a.name), ['정기예금 1호']);
});

const originalFetch = globalThis.fetch;
const originalLocal = globalThis.localStorage;
const originalSession = globalThis.sessionStorage;
globalThis.fetch = () => { throw new Error('SSR Calm UI test must not call external APIs'); };
globalThis.localStorage = createMemoryStorage();
globalThis.sessionStorage = createMemoryStorage();

const root = fileURLToPath(new URL('../', import.meta.url));
const server = await createServer({
  root,
  envDir: false,
  configFile: false,
  logLevel: 'error',
  cacheDir: 'node_modules/.vite-test-calm-ui',
  server: { middlewareMode: true, watch: null, hmr: false, ws: false },
});

try {
  const Header = (await server.ssrLoadModule('/src/components/Header.jsx')).default;
  const DashboardTab = (await server.ssrLoadModule('/src/components/Tab1Dashboard/DashboardTab.jsx')).default;
  const HoldingsPerformance = (await server.ssrLoadModule('/src/components/Tab6Analysis/HoldingsPerformance.jsx')).default;
  const PerformanceChart = (await server.ssrLoadModule('/src/components/Tab6Analysis/PerformanceChart.jsx')).default;

  const sampleAssets = [
    { id: 'vt', is_active: true },
    { id: 'b10', is_active: true },
    { id: 'gold', is_active: true },
    { id: 'b30', is_active: true },
  ];
  const sampleDashboard = {
    kpi: {
      total_stock_buy: 80000000,
      total_stock_eval: 92000000,
      total_portfolio_eval: 95000000,
      total_eval_profit: 10500000,
      total_dividend_profit: 1500000,
      total_stock_profit: 12000000,
      total_stock_return: 15.0,
    },
    cash_assets: { krw_cash: 3000000, usd_cash: 0, total_cash_krw: 3000000 },
    accounts: [
      { id: 'isa1', account_alias: '나무 ISA', account_type: 'ISA', principal_val: 12000000, annual_limit: 20000000, annual_limit_pct: 0.6 },
      { id: 'irp1', account_alias: '나무 IRP', account_type: 'IRP', principal_val: 3000000, annual_limit: 3000000, annual_limit_pct: 1.0, is_limit_exhausted: true, risk_pct: 55 },
    ],
    allocation: {
      mode: 'GROUPS',
      total_value: 95000000,
      cash_value: 3000000,
      include_cma_cash: false,
      groups: [
        {
          group_id: 'equity',
          name: '주식',
          eval_amount: 59000000,
          weight_pct: 62.1,
          target_weight_pct: 60.0,
          drift_pct: 2.1,
          members: [{ asset_id: 'vt', name: 'VT', eval_amount: 59000000, allow_buy: true, allow_sell: true }],
        },
        {
          group_id: 'us_bond',
          name: '미국채권',
          eval_amount: 24000000,
          weight_pct: 25.3,
          target_weight_pct: 30.0,
          drift_pct: -4.7,
          members: [
            { asset_id: 'b10', name: 'ACE 미국10년국채액티브', eval_amount: 14000000, allow_buy: true, allow_sell: true },
            { asset_id: 'b30', name: 'ACE 미국30년국채액티브', eval_amount: 10000000, allow_buy: false, allow_sell: false },
          ],
        },
        {
          group_id: 'gold',
          name: '금(대체투자)',
          eval_amount: 9000000,
          weight_pct: 9.5,
          target_weight_pct: 10.0,
          drift_pct: -0.5,
          members: [{ asset_id: 'gold', name: 'KRX 금현물', eval_amount: 9000000, allow_buy: true, allow_sell: true }],
        },
      ],
    },
    stock_assets: [
      {
        asset_id: 'vt',
        ticker: 'VT',
        name: 'VT',
        market: 'US',
        quantity: 84,
        unit: '주',
        buy_amount: 50000000,
        eval_amount: 59000000,
        buy_amount_usd: 36000,
        eval_amount_usd: 42500,
        avg_price: 595238,
        current_price: 702380,
        avg_price_usd: 428.57,
        current_price_usd: 505.95,
        profit_krw: 9500000,
        eval_profit_krw: 9000000,
        dividend_profit_krw: 500000,
        profit_pct: 19.0,
        allocation_group_id: 'equity',
        allocation_group_name: '주식',
        allocation_trade_status: '매수 가능',
      },
      {
        asset_id: 'b10',
        ticker: '0085P0',
        name: 'ACE 미국10년국채액티브',
        market: 'KR',
        quantity: 1156,
        unit: '주',
        buy_amount: 13500000,
        eval_amount: 14000000,
        avg_price: 11678,
        current_price: 12110,
        profit_krw: 700000,
        eval_profit_krw: 500000,
        dividend_profit_krw: 200000,
        profit_pct: 5.19,
        allocation_group_id: 'us_bond',
        allocation_group_name: '미국채권',
        allocation_trade_status: '매수 가능',
      },
      {
        asset_id: 'gold',
        ticker: 'KRX_GOLD',
        name: 'KRX 금현물',
        market: 'KR',
        quantity: 25,
        unit: 'g',
        buy_amount: 7500000,
        eval_amount: 9000000,
        avg_price: 300000,
        current_price: 360000,
        profit_krw: 1500000,
        eval_profit_krw: 1500000,
        dividend_profit_krw: 0,
        profit_pct: 20.0,
        allocation_group_id: 'gold',
        allocation_group_name: '금(대체투자)',
        allocation_trade_status: '매수 가능',
      },
      {
        asset_id: 'b30',
        ticker: '476760',
        name: 'ACE 미국30년국채액티브',
        market: 'KR',
        quantity: 920,
        unit: '주',
        buy_amount: 9000000,
        eval_amount: 10000000,
        avg_price: 9782,
        current_price: 10869,
        profit_krw: 1800000,
        eval_profit_krw: 1000000,
        dividend_profit_krw: 800000,
        profit_pct: 20.0,
        allocation_group_id: 'us_bond',
        allocation_group_name: '미국채권',
        allocation_trade_status: '기존 보유',
      },
    ],
  };

  await test('Header exposes global Calm vs Detailed toggle switch', () => {
    const html = renderToStaticMarkup(
      React.createElement(Header, {
        usdKrw: 1390,
        rateSource: 'Naver',
        viewMode: 'calm',
        onViewModeChange: () => {},
      })
    );
    assert.match(html, /적립식 모드/);
    assert.match(html, /상세 손익/);
    assert.match(html, /aria-pressed="true"[^>]*>.*적립식 모드/);
  });

  await test('DashboardTab in calm mode orders Rebalance Guide -> 4 Calm KPIs -> Core Quantity Cards + Collapsed Legacy Accordion', () => {
    const calmHtml = renderToStaticMarkup(
      React.createElement(DashboardTab, {
        dashboardData: sampleDashboard,
        assets: sampleAssets,
        viewMode: 'calm',
      })
    );

    const idxRebalance = calmHtml.indexOf('리밸런싱 가이드');
    const idxKpi1 = calmHtml.indexOf('1. 누적 투입 원금');
    const idxKpi2 = calmHtml.indexOf('2. 총 평가금액');
    const idxKpi3 = calmHtml.indexOf('3. 올해 절세 계좌 한도 달성률');
    const idxKpi4 = calmHtml.indexOf('4. 다음 최우선 매수 자산');
    const idxCoreCards = calmHtml.indexOf('핵심 적립 자산 수량 카드');
    const idxLegacyAccordion = calmHtml.indexOf('기존 보유 종목 (1개');

    assert.ok(idxRebalance > -1 && idxRebalance < idxKpi1, 'Rebalance guide must appear before KPI cards');
    assert.ok(idxKpi1 < idxKpi2 && idxKpi2 < idxKpi3 && idxKpi3 < idxKpi4, '4 Calm KPIs must follow requested order');
    assert.ok(idxKpi4 < idxCoreCards, 'Core quantity cards must appear after KPI cards');
    assert.ok(idxCoreCards < idxLegacyAccordion, 'Legacy accordion must sit below core quantity cards');

    // Verify single drift bar (정리안 1) and mobile-readable target-weight equilibrium cards (방안 B)
    assert.doesNotMatch(calmHtml, /calm-target-compare-track/);
    assert.equal((calmHtml.match(/class="weight-drift-track"/g) || []).length, 3);
    assert.match(calmHtml, /목표 60% 충족/);
    assert.match(calmHtml, /균형 약 81 주/);
    assert.match(calmHtml, /목표 30%까지\s*<strong[^>]*>약 \+372 주<\/strong>/);
    assert.match(calmHtml, /균형 약 1,528 주/);
    assert.match(calmHtml, /부족 4,500,000 원/);
    assert.match(calmHtml, /목표 10% 균형 유지/);
    assert.match(calmHtml, /균형 약 26 g/);
    assert.match(calmHtml, /기존 보유 종목 \(1개 · 자연 희석 중\)/);
    assert.match(calmHtml, /합계 10,000,000 원 · 원금 9,000,000 원/);
    assert.doesNotMatch(calmHtml, /<details class="legacy-holdings-accordion" open/);

    // Verify switching back to detailed mode restores legacy KPI titles immediately
    const detailedHtml = renderToStaticMarkup(
      React.createElement(DashboardTab, {
        dashboardData: sampleDashboard,
        assets: sampleAssets,
        viewMode: 'detailed',
      })
    );
    assert.match(detailedHtml, /총 손익 \(Total Return\)/);
    assert.match(detailedHtml, /총 수익률 \(Total Return\)/);
  });

  await test('[P1-6] HoldingsPerformance and PerformanceChart default to Principal vs Valuation in calm mode while keeping Return % as 2nd tab', () => {
    const holdingHtml = renderToStaticMarkup(
      React.createElement(HoldingsPerformance, {
        scope: 'default',
        viewMode: 'calm',
        initialData: {
          rows: [
            { date: '2026-10-05', status: 'COMPLETE', cost_krw: 60000000, value_krw: 65000000, profit_krw: 5000000, return_pct: 8.33 },
            { date: '2026-10-06', status: 'COMPLETE', cost_krw: 62000000, value_krw: 67500000, profit_krw: 5500000, return_pct: 8.87 },
          ],
        },
      })
    );
    assert.match(holdingHtml, /aria-pressed="true">원금 vs 평가액/);
    assert.ok(holdingHtml.indexOf('>원금 vs 평가액<') < holdingHtml.indexOf('>수익률<'));
    assert.match(holdingHtml, /누적 투입 원금\(매입원가\)/);

    const perfHtml = renderToStaticMarkup(
      React.createElement(PerformanceChart, {
        viewMode: 'calm',
        baselineDate: '2026-10-05',
        dailyReports: [
          { kind: '일', label: '2026-10-05', start: '2026-10-05', end: '2026-10-05', start_value: 50000000, net_flow: 0, value_krw: 50000000, profit: 0, return_pct: 0, record_kind: 'baseline' },
          { kind: '일', label: '2026-10-06', start: '2026-10-05', end: '2026-10-06', start_value: 50000000, net_flow: 2000000, value_krw: 52600000, profit: 600000, return_pct: 1.15, record_kind: 'close', previous_close_date: '2026-10-05' },
        ],
      })
    );
    assert.match(perfHtml, /aria-pressed="true">원금 vs 평가액/);
    assert.ok(perfHtml.indexOf('>원금 vs 평가액<') < perfHtml.indexOf('>수익률 (%)<'));
    assert.match(perfHtml, /투입 원금 <strong>52,000,000 원<\/strong>/);
    assert.match(perfHtml, /총 평가액 <strong[^>]*>52,600,000 원<\/strong>/);
  });
} finally {
  await server.close();
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocal;
  globalThis.sessionStorage = originalSession;
}
