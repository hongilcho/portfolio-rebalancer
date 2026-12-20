import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { fileURLToPath } from 'node:url';

import {
  buildSettlementRequest,
  formatCheckTime,
  latestCheckedAt,
  statusLabel,
} from '../src/utils/brokerBalanceAlert.js';

const root = fileURLToPath(new URL('../', import.meta.url));
const server = await createServer({
  root,
  logLevel: 'error',
  cacheDir: 'node_modules/.vite-test-broker-alert',
  server: { middlewareMode: true, watch: null, hmr: false, ws: false },
});

const { default: BrokerBalanceBanner } = await server.ssrLoadModule('/src/components/common/BrokerBalanceBanner.jsx');

test.after(async () => {
  await server.close();
});

test('buildSettlementRequest maps micro KRW/USD drifts and rejects material or CMA items', () => {
  const item = {
    id: 'chk1',
    portfolio_id: 'p1',
    account_id: 'acc1',
    account_type: '일반',
    status: 'MICRO_FEE_DRIFT',
    checked_at: '2026-12-20T07:00:00+00:00',
    slot: '16:00',
    summary: { recommended_action: 'SETTLE_COST' },
  };
  const krwReq = buildSettlementRequest(item, {
    currency: 'KRW',
    target_balance: 49820,
    classification: 'COST_SETTLEMENT',
    default_reason: '소액 수수료 정산',
  });
  assert.equal(krwReq.source, 'namuh_check');
  assert.equal(krwReq.currency, 'KRW');
  assert.equal(krwReq.balance, 49820);
  assert.equal(krwReq.classification, 'COST_SETTLEMENT');

  const usdReq = buildSettlementRequest(item, {
    currency: 'USD',
    target_balance: 99.85,
    classification: 'COST_SETTLEMENT',
    default_reason: '외화 소액 수수료 정산',
  });
  assert.equal(usdReq.currency, 'USD');
  assert.equal(usdReq.balance, 99.85);

  // Material mismatch & CMA must never prefill direct settlement
  assert.equal(buildSettlementRequest({ ...item, status: 'MATERIAL_MISMATCH' }, { currency: 'KRW', target_balance: 0, classification: 'BALANCE_SETTLEMENT' }), null);
  assert.equal(buildSettlementRequest({ ...item, account_type: 'CMA', summary: { recommended_action: 'REVIEW_CMA' } }, { currency: 'KRW', target_balance: 1000, classification: 'BALANCE_SETTLEMENT' }), null);

  assert.equal(statusLabel('MICRO_FEE_DRIFT'), '소액 수수료·반올림 추정');
  assert.match(formatCheckTime('2026-12-20T07:00:00Z'), /12\/20 16:00/);
  assert.equal(latestCheckedAt({ items: [{ checked_at: '2026-12-20T07:00:00Z' }] }), '2026-12-20T07:00:00Z');
});

test('BrokerBalanceBanner hides on dashboard when matched and shows compact status on history tab', () => {
  const matchedData = {
    supported_account_count: 2,
    active_mismatch_count: 0,
    active_items: [],
    items: [{ id: 'c1', checked_at: '2026-12-20T07:00:00Z', status: 'MATCHED' }],
    schedule: { slots: ['07:30', '16:00'] },
  };
  const hiddenHtml = renderToStaticMarkup(React.createElement(BrokerBalanceBanner, {
    data: matchedData,
    showWhenMatched: false,
  }));
  assert.equal(hiddenHtml, '');

  const shownHtml = renderToStaticMarkup(React.createElement(BrokerBalanceBanner, {
    data: matchedData,
    showWhenMatched: true,
    onRunCheck: () => {},
  }));
  assert.match(shownHtml, /07:30 · 16:00/);
  assert.match(shownHtml, /확인 필요한 차이 없음/);
  assert.match(shownHtml, /지금 다시 대조/);
});

test('BrokerBalanceBanner renders distinct safe actions for micro drift, CMA, and holding mismatch', () => {
  const data = {
    supported_account_count: 3,
    active_mismatch_count: 3,
    schedule: { slots: ['07:30', '16:00'] },
    items: [],
    active_items: [
      {
        id: 'chk_micro',
        portfolio_id: 'p1',
        account_id: 'a1',
        account_alias: '일반위탁',
        account_type: '일반',
        status: 'MICRO_FEE_DRIFT',
        checked_at: '2026-12-20T07:00:00Z',
        book_krw: 50000,
        broker_krw: 49820,
        delta_krw: -180,
        book_usd: 100,
        broker_usd: 99.85,
        delta_usd: -0.15,
        holding_mismatches: [],
        summary: {
          recommended_action: 'SETTLE_COST',
          reason_text: '소액 수수료·절사 반올림 차이로 추정됩니다.',
          settlement_suggestions: [
            { currency: 'KRW', target_balance: 49820, classification: 'COST_SETTLEMENT', default_reason: '원화 정산' },
            { currency: 'USD', target_balance: 99.85, classification: 'COST_SETTLEMENT', default_reason: '달러 정산' },
          ],
        },
      },
      {
        id: 'chk_cma',
        portfolio_id: 'p1',
        account_id: 'a2',
        account_alias: '나무 CMA',
        account_type: 'CMA',
        status: 'UNRECORDED_CREDIT',
        checked_at: '2026-12-20T07:00:00Z',
        book_krw: 1000000,
        broker_krw: 1000450,
        delta_krw: 450,
        holding_mismatches: [],
        summary: {
          recommended_action: 'REVIEW_CMA',
          reason_text: '미반영 CMA 이자를 확인해주세요.',
          settlement_suggestions: [],
        },
      },
      {
        id: 'chk_qty',
        portfolio_id: 'p1',
        account_id: 'a3',
        account_alias: '금현물',
        account_type: '금현물',
        status: 'MATERIAL_MISMATCH',
        checked_at: '2026-12-20T07:00:00Z',
        book_krw: 10000,
        broker_krw: 10000,
        delta_krw: 0,
        holding_mismatches: [{ ticker: 'M04020000', name: 'KRX 금현물', book_quantity: 10, broker_quantity: 12, delta_quantity: 2 }],
        summary: {
          recommended_action: 'REVIEW_LEDGER',
          reason_text: '보유 수량 불일치 1건',
          settlement_suggestions: [],
        },
      },
    ],
  };

  const html = renderToStaticMarkup(React.createElement(BrokerBalanceBanner, {
    data,
    onRunCheck: () => {},
    onDismiss: () => {},
    onSettle: () => {},
    onReviewCma: () => {},
    onReviewLedger: () => {},
  }));

  assert.match(html, /확인 필요 3건/);
  assert.match(html, /원화 확인 후 정산/);
  assert.match(html, /달러 확인 후 정산/);
  assert.match(html, /CMA 잔고·이자 확인/);
  assert.match(html, /보유 수량: KRX 금현물 \(앱 10 → 나무 12\)/);
  assert.match(html, /거래·장부 확인하기/);
  assert.match(html, /다음 점검까지 숨김/);
});
