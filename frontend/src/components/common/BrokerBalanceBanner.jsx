import React from 'react';
import './BrokerBalanceBanner.css';
import { formatKRW, formatUSD } from '../../utils/formatters';
import {
  buildSettlementRequest,
  formatCheckTime,
  latestCheckedAt,
  statusLabel,
  statusTone,
} from '../../utils/brokerBalanceAlert';

function signedKRW(value) {
  const num = Number(value) || 0;
  return `${num > 0 ? '+' : ''}${formatKRW(num)}`;
}

function signedUSD(value) {
  const num = Number(value) || 0;
  return `${num > 0 ? '+' : ''}${formatUSD(num)}`;
}

export default function BrokerBalanceBanner({
  data,
  running = false,
  error = '',
  showWhenMatched = false,
  onRunCheck,
  onDismiss,
  onSettle,
  onReviewCma,
  onReviewLedger,
}) {
  if (!data || !data.supported_account_count) return null;

  const activeItems = data.active_items || [];
  const lastAt = latestCheckedAt(data);
  const slotsLabel = (data.schedule?.slots || ['07:30', '16:00']).join(' · ');

  if (activeItems.length === 0) {
    if (!showWhenMatched) return null;
    return (
      <section className="section-card broker-balance-banner is-matched" aria-label="나무 잔고 대조 상태">
        <div className="broker-balance-header">
          <div className="broker-balance-title-group">
            <strong>나무 잔고 대조</strong>
            <span className="broker-balance-meta">
              매일 {slotsLabel} 점검 · 최근 확인 {formatCheckTime(lastAt)} · 확인 필요한 차이 없음
            </span>
          </div>
          {onRunCheck && (
            <button type="button" className="btn btn-secondary btn-sm" disabled={running} onClick={onRunCheck}>
              {running ? '대조 중…' : '지금 다시 대조'}
            </button>
          )}
        </div>
        {error && <p role="alert" className="broker-balance-error">{error}</p>}
      </section>
    );
  }

  const hasMaterial = activeItems.some((item) => item.status === 'MATERIAL_MISMATCH');

  return (
    <section
      className={`section-card broker-balance-banner${hasMaterial ? ' is-material' : ''}`}
      role="region"
      aria-label="나무 잔고 대조 알림"
    >
      <div className="broker-balance-header">
        <div className="broker-balance-title-group">
          <strong>나무 잔고 대조 · 확인 필요 {activeItems.length}건</strong>
          <span className="broker-balance-meta">
            매일 {slotsLabel} 자동 대조 · 최근 확인 {formatCheckTime(lastAt)} · 자동 수정 없이 확인 후 정산
          </span>
        </div>
        {onRunCheck && (
          <button type="button" className="btn btn-secondary btn-sm" disabled={running} onClick={onRunCheck}>
            {running ? '대조 중…' : '지금 다시 대조'}
          </button>
        )}
      </div>

      {error && <p role="alert" className="broker-balance-error">{error}</p>}

      <div className="broker-balance-list">
        {activeItems.map((item) => {
          const suggestions = item.summary?.settlement_suggestions || [];
          const action = item.summary?.recommended_action;
          const krwDelta = item.live_delta_krw ?? item.delta_krw;
          const usdDelta = item.live_delta_usd ?? item.delta_usd;
          const liveKrw = item.live_krw ?? item.book_krw;
          const liveUsd = item.live_usd ?? item.book_usd;
          const showKrw = item.broker_krw != null && krwDelta != null && Math.abs(krwDelta) >= 0.5;
          const showUsd = item.broker_usd != null && usdDelta != null && Math.abs(usdDelta) >= 0.005;
          const holdingDiffs = item.holding_mismatches || [];

          return (
            <div key={item.id} className="broker-balance-item">
              <div className="broker-balance-item-top">
                <div className="broker-balance-title-group">
                  <strong>{item.account_alias || item.account_id}</strong>
                  <span className={`broker-balance-badge tone-${statusTone(item.status)}`}>
                    {statusLabel(item.status)}
                  </span>
                </div>
                <span className="broker-balance-meta">{formatCheckTime(item.checked_at)}</span>
              </div>

              {(showKrw || showUsd || holdingDiffs.length > 0) && (
                <div className="broker-balance-diffs">
                  {showKrw && (
                    <span>
                      원화: 앱 {formatKRW(liveKrw)} → 나무 {formatKRW(item.broker_krw)} (<strong>{signedKRW(krwDelta)}</strong>)
                    </span>
                  )}
                  {showUsd && (
                    <span>
                      달러: 앱 {formatUSD(liveUsd)} → 나무 {formatUSD(item.broker_usd)} (<strong>{signedUSD(usdDelta)}</strong>)
                    </span>
                  )}
                  {holdingDiffs.map((h) => (
                    <span key={`${item.id}-${h.ticker}`}>
                      보유 수량: {h.name || h.ticker} (앱 {h.book_quantity} → 나무 {h.broker_quantity})
                    </span>
                  ))}
                </div>
              )}

              {item.summary?.reason_text && (
                <p className="broker-balance-reason">{item.summary.reason_text}</p>
              )}

              <div className="broker-balance-actions">
                {action === 'REVIEW_CMA' && onReviewCma && (
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => onReviewCma(item)}>
                    CMA 잔고·이자 확인
                  </button>
                )}
                {action !== 'REVIEW_CMA' && suggestions.map((suggestion) => {
                  const req = buildSettlementRequest(item, suggestion);
                  if (!req || !onSettle) return null;
                  const label = suggestion.currency === 'USD' ? '달러 확인 후 정산' : '원화 확인 후 정산';
                  return (
                    <button
                      key={`${item.id}-${suggestion.currency}`}
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => onSettle(req)}
                    >
                      {label}
                    </button>
                  );
                })}
                {item.status === 'MATERIAL_MISMATCH' && action !== 'REVIEW_CMA' && onReviewLedger && (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => onReviewLedger(item)}>
                    거래·장부 확인하기
                  </button>
                )}
                {onDismiss && (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => onDismiss(item.id)}>
                    다음 점검까지 숨김
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
