"""Unit tests for pure NH broker balance check scheduling and classification logic."""
from datetime import datetime, timezone

from logic import broker_reconciliation as br


def _kst(year, month, day, hour, minute):
    return datetime(year, month, day, hour, minute, tzinfo=br.KST).astimezone(timezone.utc)


def test_due_slot_windows_for_0730_and_1600_kst():
    assert br.due_slot(_kst(2026, 12, 20, 7, 29), set()) is None
    assert br.due_slot(_kst(2026, 12, 20, 7, 30), set()) == '07:30'
    assert br.due_slot(_kst(2026, 12, 20, 8, 29), set()) == '07:30'
    assert br.due_slot(_kst(2026, 12, 20, 8, 30), set()) is None
    assert br.due_slot(_kst(2026, 12, 20, 7, 45), {'07:30'}) is None

    assert br.due_slot(_kst(2026, 12, 20, 15, 59), {'07:30'}) is None
    assert br.due_slot(_kst(2026, 12, 20, 16, 0), {'07:30'}) == '16:00'
    assert br.due_slot(_kst(2026, 12, 20, 16, 59), {'07:30'}) == '16:00'
    assert br.due_slot(_kst(2026, 12, 20, 17, 0), {'07:30'}) is None
    assert br.due_slot(_kst(2026, 12, 20, 16, 10), {'07:30', '16:00'}) is None


def test_next_check_at_advances_across_slots_and_days():
    assert br.next_check_at(_kst(2026, 12, 20, 6, 0)).startswith('2026-12-20T07:30:00+09:00')
    assert br.next_check_at(_kst(2026, 12, 20, 7, 30)).startswith('2026-12-20T16:00:00+09:00')
    assert br.next_check_at(_kst(2026, 12, 20, 16, 0)).startswith('2026-12-21T07:30:00+09:00')


def test_supported_account_filtering():
    assert br.is_supported_account({'account_type': '종합매매', 'account_no': '205-01-123456'}) is True
    assert br.is_supported_account({'account_type': '일반', 'account_no': '20501123456'}) is True
    assert br.is_supported_account({'account_type': '금현물', 'account_no': '205-05-123456'}) is True
    assert br.is_supported_account({'account_type': 'CMA', 'account_no': '212-01-123456'}) is True

    for unsupported in ('ISA', 'IRP', '연금저축계좌', '연금', 'PENSION', '정기예금'):
        assert br.is_supported_account({'account_type': unsupported, 'account_no': '212-02-123456'}) is False
    assert br.is_supported_account({'account_type': '일반', 'account_no': ''}) is False


def test_classify_exact_match_and_omitted_ticker_never_inferred_zero():
    account = {'id': 'acc1', 'account_alias': '일반위탁', 'account_type': '일반', 'deposit_krw': 100000.2, 'deposit_usd': 50.002}
    broker = {'deposit_krw': 100000.0, 'deposit_usd': 50.0, 'holdings': [{'ticker': 'VT', 'quantity': 10}]}
    holdings = [
        {'account_id': 'acc1', 'asset_id': 'ast_vt', 'quantity': 10},
        {'account_id': 'acc1', 'asset_id': 'ast_kr', 'quantity': 5},  # omitted from broker response
    ]
    assets = {'VT': {'id': 'ast_vt', 'name': 'VT'}, '069500': {'id': 'ast_kr', 'name': 'KODEX 200'}}

    res = br.classify_balance_check(account, broker, holdings, assets)
    assert res['status'] == 'MATCHED'
    assert res['holding_mismatches'] == []
    assert res['summary']['settlement_suggestions'] == []


def test_classify_micro_fee_drift_respects_1000_krw_and_1_usd_thresholds():
    assets = {'VT': {'id': 'ast_vt', 'name': 'VT'}}
    holdings = [{'account_id': 'acc1', 'asset_id': 'ast_vt', 'quantity': 10}]

    # KRW exact boundary: -1,000 KRW -> MICRO_FEE_DRIFT
    acc_krw = {'id': 'acc1', 'account_alias': '일반', 'account_type': '일반', 'deposit_krw': 50000, 'deposit_usd': 0}
    res_ok = br.classify_balance_check(acc_krw, {'deposit_krw': 49000, 'deposit_usd': 0, 'holdings': [{'ticker': 'VT', 'quantity': 10}]}, holdings, assets)
    assert res_ok['status'] == 'MICRO_FEE_DRIFT'
    assert res_ok['summary']['recommended_action'] == 'SETTLE_COST'
    assert len(res_ok['summary']['settlement_suggestions']) == 1
    assert res_ok['summary']['settlement_suggestions'][0]['currency'] == 'KRW'
    assert res_ok['summary']['settlement_suggestions'][0]['classification'] == 'COST_SETTLEMENT'
    assert res_ok['summary']['settlement_suggestions'][0]['target_balance'] == 49000.0

    # KRW over boundary: -1,001 KRW -> MATERIAL_MISMATCH (no blind prefill)
    res_over = br.classify_balance_check(acc_krw, {'deposit_krw': 48999, 'deposit_usd': 0, 'holdings': [{'ticker': 'VT', 'quantity': 10}]}, holdings, assets)
    assert res_over['status'] == 'MATERIAL_MISMATCH'
    assert res_over['summary']['recommended_action'] == 'REVIEW_LEDGER'
    assert res_over['summary']['settlement_suggestions'] == []

    # USD exact boundary: -$1.00 -> MICRO_FEE_DRIFT
    acc_usd = {'id': 'acc1', 'account_alias': '해외', 'account_type': '일반', 'deposit_krw': 0, 'deposit_usd': 100.0}
    res_usd_ok = br.classify_balance_check(acc_usd, {'deposit_krw': 0, 'deposit_usd': 99.0, 'holdings': [{'ticker': 'VT', 'quantity': 10}]}, holdings, assets)
    assert res_usd_ok['status'] == 'MICRO_FEE_DRIFT'
    assert res_usd_ok['summary']['settlement_suggestions'][0]['currency'] == 'USD'
    assert res_usd_ok['summary']['settlement_suggestions'][0]['target_balance'] == 99.0

    # USD over boundary: -$1.01 -> MATERIAL_MISMATCH
    res_usd_over = br.classify_balance_check(acc_usd, {'deposit_krw': 0, 'deposit_usd': 98.99, 'holdings': [{'ticker': 'VT', 'quantity': 10}]}, holdings, assets)
    assert res_usd_over['status'] == 'MATERIAL_MISMATCH'
    assert res_usd_over['summary']['settlement_suggestions'] == []


def test_classify_unrecorded_credit_cma_and_holding_mismatch():
    # Small positive credit -> UNRECORDED_CREDIT with BALANCE_SETTLEMENT suggestion
    acc = {'id': 'acc1', 'account_alias': '해외', 'account_type': '일반', 'deposit_krw': 10000, 'deposit_usd': 10.0}
    res_credit = br.classify_balance_check(acc, {'deposit_krw': 10000, 'deposit_usd': 10.50, 'holdings': []}, [], {})
    assert res_credit['status'] == 'UNRECORDED_CREDIT'
    assert res_credit['summary']['settlement_suggestions'][0]['classification'] == 'BALANCE_SETTLEMENT'

    # CMA always routes to REVIEW_CMA with no direct settlement prefill
    cma_acc = {'id': 'acc_cma', 'account_alias': 'CMA', 'account_type': 'CMA', 'deposit_krw': 1000000, 'deposit_usd': 0}
    res_cma = br.classify_balance_check(cma_acc, {'deposit_krw': 1000450, 'holdings': []}, [], {})
    assert res_cma['status'] == 'UNRECORDED_CREDIT'
    assert res_cma['summary']['recommended_action'] == 'REVIEW_CMA'
    assert res_cma['summary']['settlement_suggestions'] == []

    # Holding quantity mismatch overrides even exact cash match
    assets = {'069500': {'id': 'a1', 'name': 'KODEX 200'}}
    holdings = [{'account_id': 'acc1', 'asset_id': 'a1', 'quantity': 10}]
    res_qty = br.classify_balance_check(acc, {'deposit_krw': 10000, 'deposit_usd': 10.0, 'holdings': [{'ticker': '069500', 'quantity': 12}]}, holdings, assets)
    assert res_qty['status'] == 'MATERIAL_MISMATCH'
    assert len(res_qty['holding_mismatches']) == 1
    assert res_qty['holding_mismatches'][0]['delta_quantity'] == 2.0
    assert res_qty['summary']['settlement_suggestions'] == []


def test_evaluate_live_status_auto_resolves_when_book_updated():
    row = {
        'status': 'MICRO_FEE_DRIFT',
        'broker_krw': 49820.0,
        'broker_usd': 10.0,
        'holding_mismatches': [],
        'dismissed_at': None,
    }
    before = br.evaluate_live_status(row, {'id': 'acc1', 'deposit_krw': 50000.0, 'deposit_usd': 10.0}, [])
    assert before['active'] is True
    assert before['resolved'] is False
    assert before['live_delta_krw'] == -180.0

    # After user confirms settlement in CashSettlementPanel -> book now equals 49,820
    after = br.evaluate_live_status(row, {'id': 'acc1', 'deposit_krw': 49820.0, 'deposit_usd': 10.0}, [])
    assert after['resolved'] is True
    assert after['active'] is False

    # Dismissed hides alert even if still mismatched
    dismissed_row = {**row, 'dismissed_at': '2026-12-20T07:05:00+00:00'}
    dismissed = br.evaluate_live_status(dismissed_row, {'id': 'acc1', 'deposit_krw': 50000.0, 'deposit_usd': 10.0}, [])
    assert dismissed['dismissed'] is True
    assert dismissed['active'] is False
