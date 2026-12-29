import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { fileURLToPath } from 'node:url';

import {
  applyCounterpartyAccount,
  hydrateCandidate,
  kindBadgeLabel,
  previewSelectedCandidates,
  toNoticeApiRow,
  validateCandidateForCommit,
} from '../src/utils/namuhActivitySync.js';

const root = fileURLToPath(new URL('../', import.meta.url));
const server = await createServer({
  root,
  logLevel: 'error',
  cacheDir: 'node_modules/.vite-test-namuh-discovery',
  server: { middlewareMode: true, watch: null, hmr: false, ws: false },
});

const { default: NamuhActivityDiscovery } = await server.ssrLoadModule(
  '/src/components/Tab4History/NamuhActivityDiscovery.jsx'
);

test.after(async () => {
  await server.close();
});

const sampleDiscovery = {
  exchange_rate: 1390,
  accounts: [
    { id: 'acc_cma', portfolio_id: 'default', portfolio_name: '미래 성장포트', account_alias: '현금저장소', account_type: 'CMA', deposit_krw: 2500000, deposit_usd: 0, fee_schedule: {} },
    { id: 'acc_isa', portfolio_id: 'default', portfolio_name: '미래 성장포트', account_alias: '본인 ISA', account_type: 'ISA', deposit_krw: 10000, deposit_usd: 0, fee_schedule: {} },
    { id: 'acc_liq', portfolio_id: 'general', portfolio_name: '일반투자', account_alias: '유동성창고', account_type: '종합매매', deposit_krw: 50000, deposit_usd: 150, fee_schedule: {} },
  ],
  assets: [
    { id: 'ast_mmf', portfolio_id: 'general', name: 'KODEX 머니마켓액티브', ticker: '488770', market: 'KR', allowed_accounts: ['acc_liq'] },
    { id: 'ast_sgov', portfolio_id: 'general', name: 'iShares SGOV', ticker: 'SGOV', market: 'US', allowed_accounts: ['acc_liq'] },
  ],
  usd_states: {
    acc_liq: { account_id: 'acc_liq', usd_balance: 150, cost_krw: 207000, last_event_date: '2026-12-20' },
  },
};

test('hydrateCandidate, counterparty selection, validation and multi-portfolio batch sequencing work cleanly', () => {
  // 1. Unpaired '대체출금' from CMA -> initially blocks commit until counterparty selected
  const rawTransfer = {
    id: 'c1',
    fingerprint: 'a'.repeat(64),
    portfolio_id: 'default',
    portfolio_name: '미래 성장포트',
    account_id: 'acc_cma',
    account_alias: '현금저장소',
    event_date: '2026-12-28',
    kind: 'WITHDRAW',
    actionable: true,
    status: 'UNRECORDED',
    summary_label: '대체출금',
    krw_amount: 2000000,
    external: false,
    cross_portfolio: false,
    default_selected: false,
  };

  let hydratedTransfer = hydrateCandidate(rawTransfer);
  assert.equal(hydratedTransfer.selected, false);
  assert.equal(kindBadgeLabel(hydratedTransfer), '계좌 이체');
  assert.match(validateCandidateForCommit(hydratedTransfer, sampleDiscovery).join(' '), /이체 상대 계좌/);

  // Pick same-portfolio ISA -> crossPortfolio stays false and validation passes
  hydratedTransfer = {
    ...applyCounterpartyAccount(hydratedTransfer, 'acc_isa', sampleDiscovery.accounts),
    selected: true,
  };
  assert.equal(hydratedTransfer.crossPortfolio, false);
  assert.equal(hydratedTransfer.destinationAccountId, 'acc_isa');
  assert.deepEqual(validateCandidateForCommit(hydratedTransfer, sampleDiscovery), []);

  // Pick cross-portfolio 유동성창고 -> crossPortfolio becomes true automatically, and feeds Batch 2 expected_cash!
  const crossTransfer = {
    ...applyCounterpartyAccount(hydratedTransfer, 'acc_liq', sampleDiscovery.accounts),
    krwAmount: 300000,
    selected: true,
  };
  assert.equal(crossTransfer.crossPortfolio, true);

  // Batch 2 in 'general': buy 488770 using the 300,000 KRW transferred from CMA + existing 50,000 KRW = 350,000 KRW!
  const mmfBuy = hydrateCandidate({
    id: 'c2',
    fingerprint: 'b'.repeat(64),
    portfolio_id: 'general',
    portfolio_name: '일반투자',
    account_id: 'acc_liq',
    account_alias: '유동성창고',
    event_date: '2026-12-28',
    kind: 'BUY',
    actionable: true,
    status: 'UNRECORDED',
    summary_label: '현금매수',
    trade_currency: 'KRW',
    asset_id: 'ast_mmf',
    asset_name: 'KODEX 머니마켓액티브',
    ticker: '488770',
    quantity: 3,
    price: 103000,
    krw_amount: 309000,
    broker_order_no: '3001',
    default_selected: true,
  });

  const sgovBuy = hydrateCandidate({
    id: 'c3',
    fingerprint: 'c'.repeat(64),
    portfolio_id: 'general',
    portfolio_name: '일반투자',
    account_id: 'acc_liq',
    account_alias: '유동성창고',
    event_date: '2026-12-28',
    kind: 'BUY',
    actionable: true,
    status: 'UNRECORDED',
    summary_label: '해외주식 매수',
    trade_currency: 'USD',
    asset_id: 'ast_sgov',
    asset_name: 'iShares SGOV',
    ticker: 'SGOV',
    quantity: 1,
    price: 100.42,
    usd_amount: 100.42,
    broker_order_no: '4001',
    default_selected: true,
  });

  const apiRow = toNoticeApiRow(sgovBuy, sampleDiscovery);
  assert.equal(apiRow.import_source, 'NAMUH_API');
  assert.equal(apiRow.trade_currency, 'USD');
  assert.equal(apiRow.broker_order_no, '4001');

  const preview = previewSelectedCandidates([crossTransfer, mmfBuy, sgovBuy], sampleDiscovery);
  assert.deepEqual(preview.errors, []);
  assert.equal(preview.batches.length, 2);
  assert.equal(preview.batches[0].portfolioId, 'default');
  assert.equal(preview.batches[0].expectedCash.acc_liq.deposit_krw, 50000);
  // Batch 2 ('general') must expect 350,000 KRW (after Batch 1's +300,000 cross-portfolio transfer!)
  assert.equal(preview.batches[1].portfolioId, 'general');
  assert.equal(preview.batches[1].expectedCash.acc_liq.deposit_krw, 350000);

  const liqProjected = preview.touchedAccounts.find((a) => a.account_id === 'acc_liq');
  assert.equal(liqProjected.after_krw, 41000);
  assert.ok(Math.abs(liqProjected.after_usd - 49.58) < 1e-6);
});

test('NamuhActivityDiscovery renders accessible mobile-first search controls', () => {
  const html = renderToStaticMarkup(
    React.createElement(NamuhActivityDiscovery, {
      portfolioId: 'default',
      accounts: sampleDiscovery.accounts,
    })
  );
  assert.match(html, /나무 미반영 거래내역 탐색/);
  assert.match(html, /<search>/);
  assert.match(html, /탐색 기간/);
  assert.match(html, /전체 포트폴리오 통합/);
  assert.match(html, /미반영 거래내역 탐색/);
});

test('gold BUY candidate carries broker-confirmed fee and projects exact remaining cash', () => {
  const discovery = {
    exchange_rate: 1390,
    accounts: [
      { id: 'acc_gold', portfolio_id: 'default', portfolio_name: '미래 성장포트', account_alias: '금현물계좌', account_type: '금현물', deposit_krw: 0, deposit_usd: 0, fee_schedule: {} },
    ],
    assets: [
      { id: 'ast_gold', portfolio_id: 'default', name: 'KRX 금99.99_1kg', ticker: 'M04020000', market: 'KR', allowed_accounts: ['acc_gold'] },
    ],
    usd_states: {},
  };
  const goldDeposit = hydrateCandidate({
    id: 'gd1',
    fingerprint: 'd'.repeat(64),
    portfolio_id: 'default',
    portfolio_name: '미래 성장포트',
    account_id: 'acc_gold',
    account_alias: '금현물계좌',
    event_date: '2026-12-28',
    kind: 'DEPOSIT',
    actionable: true,
    status: 'UNRECORDED',
    summary_label: '이체입금',
    external: true,
    krw_amount: 2520000,
    default_selected: true,
  });
  const goldBuy = hydrateCandidate({
    id: 'gb1',
    fingerprint: 'e'.repeat(64),
    portfolio_id: 'default',
    portfolio_name: '미래 성장포트',
    account_id: 'acc_gold',
    account_alias: '금현물계좌',
    event_date: '2026-12-28',
    kind: 'BUY',
    actionable: true,
    status: 'UNRECORDED',
    summary_label: '금현물 매수',
    trade_currency: 'KRW',
    unit_label: 'g',
    asset_id: 'ast_gold',
    asset_name: 'KRX 금99.99_1kg',
    ticker: 'M04020000',
    quantity: 16,
    price: 156030,
    krw_amount: 2496480,
    fee_amount: 5489,
    fee_detail: { commission: 4990, vat: 499 },
    broker_order_no: '312484',
    default_selected: true,
  });

  const apiRow = toNoticeApiRow(goldBuy, discovery);
  assert.equal(apiRow.fee_amount, 5489);
  assert.equal(apiRow.import_source, 'NAMUH_API');

  const preview = previewSelectedCandidates([goldDeposit, goldBuy], discovery);
  assert.deepEqual(preview.errors, []);
  const goldProjected = preview.touchedAccounts.find((a) => a.account_id === 'acc_gold');
  assert.equal(goldProjected.after_krw, 18031);

  // Explicit fee shortfall must fail preview cleanly (matches backend trade_costs.apply)
  const shortDeposit = { ...goldDeposit, krwAmount: 2500000 };
  const shortPreview = previewSelectedCandidates([shortDeposit, goldBuy], discovery);
  assert.ok(shortPreview.errors.length > 0);
});
