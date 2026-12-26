/**
 * 핵심 적립 자산 수량 중심 카드 그리드 (CoreAccumulationCards.jsx)
 * ================================================================
 * '매수 가능' 핵심 적립 종목(예: VT, ACE 미국10년국채액티브, KRX 금현물)을
 * 1순위: 보유 수량 (가장 큰 타이포그래피) + 다음 목표 수량 마일스톤 바
 * 2순위: 누적 매수원금 & 현재 평가금액
 * 3순위: 무채색 접힘 보조 정보(평가손익 / 배당금 / 총수익률 / 환차 분해)
 * 위계로 렌더링합니다.
 */

import React, { useState } from 'react';
import { Target } from 'lucide-react';
import { formatKRW, formatUSD, formatQuantity, formatPercent } from '../../utils/formatters';
import {
  milestoneStorageKeyForAsset,
  readCustomMilestones,
  saveCustomMilestone,
  resolveQuantityMilestone,
} from '../../utils/quantityMilestones';

export default function CoreAccumulationCards({
  items = [],
  currencyMode = 'KRW',
}) {
  const [customMilestones, setCustomMilestones] = useState(() => readCustomMilestones());
  const [editingKey, setEditingKey] = useState(null);
  const [draftTarget, setDraftTarget] = useState('');

  if (!items || items.length === 0) return null;

  const openMilestoneEditor = (assetKey, currentTarget) => {
    setEditingKey(assetKey);
    setDraftTarget(String(currentTarget || ''));
  };

  const handleSaveMilestone = (assetKey) => {
    const updated = saveCustomMilestone(assetKey, draftTarget);
    setCustomMilestones({ ...updated });
    setEditingKey(null);
  };

  const handleResetMilestone = (assetKey) => {
    const updated = saveCustomMilestone(assetKey, null);
    setCustomMilestones({ ...updated });
    setEditingKey(null);
  };

  return (
    <div className="core-qty-grid" aria-label="핵심 적립 자산 수량 카드">
      {items.map((item) => {
        const isUs = item.market === 'US';
        const isUsdMode = currencyMode === 'USD' && isUs;
        const unit = item.unit || '주';
        const assetKey = milestoneStorageKeyForAsset(item);
        const milestone = resolveQuantityMilestone(item.quantity, customMilestones[assetKey]);

        const buyDisplay = isUsdMode ? formatUSD(item.buy_amount_usd) : formatKRW(item.buy_amount);
        const evalDisplay = isUsdMode ? formatUSD(item.eval_amount_usd) : formatKRW(item.eval_amount);
        const avgDisplay = isUsdMode ? formatUSD(item.avg_price_usd) : formatKRW(item.avg_price);
        const currDisplay = isUsdMode ? formatUSD(item.current_price_usd) : formatKRW(item.current_price);

        const profitVal = isUsdMode ? (item.profit_usd || 0) : (item.profit_krw || 0);
        const returnVal = isUsdMode ? (item.profit_pct_usd ?? item.profit_pct) : item.profit_pct;
        const profitDisplay = isUsdMode
          ? formatUSD(item.profit_usd, true)
          : `${profitVal > 0 ? '+' : ''}${formatKRW(item.profit_krw)}`;
        const hasDividend = (item.dividend_profit_krw || 0) > 0 || (item.dividend_profit_usd || 0) > 0;

        return (
          <article key={item.asset_id} className="core-qty-card">
            {/* Header: Name, Ticker, Group Badge */}
            <div className="core-qty-card-head">
              <div>
                <div className="core-qty-asset-name">{item.name}</div>
                <div className="core-qty-asset-meta">
                  {item.ticker ? `${item.ticker} · ` : ''}
                  {isUs ? '미국 상장(US)' : '국내(KR)'}
                  {item.weight_pct != null ? ` · 비중 ${Number(item.weight_pct).toFixed(1)}%` : ''}
                </div>
              </div>
              <span
                className="badge"
                style={{
                  background: 'var(--drift-under-bg)',
                  color: 'var(--drift-under)',
                  flexShrink: 0,
                }}
              >
                {item.allocation_group_name || '핵심 적립'}
              </span>
            </div>

            {/* Tier 1: Hero Holding Quantity */}
            <div className="core-qty-hero-row">
              <div className="core-qty-hero" aria-label={`${item.name} 보유 수량`}>
                {formatQuantity(item.quantity, unit)}
              </div>
              <span className="core-qty-hero-caption">보유 수량</span>
            </div>

            {/* [P1-5] Quantity Milestone Progress Bar */}
            <div className="core-milestone-box">
              <div className="core-milestone-head">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                  <Target size={13} />
                  <span>
                    다음 목표:{' '}
                    <strong>
                      {formatQuantity(milestone.current, unit)} / {formatQuantity(milestone.target, unit)}
                    </strong>
                    {' '}({milestone.pct.toFixed(1)}%)
                  </span>
                </span>
                <button
                  type="button"
                  className="core-milestone-edit-btn"
                  onClick={() => (editingKey === assetKey ? setEditingKey(null) : openMilestoneEditor(assetKey, milestone.target))}
                >
                  {milestone.isCustom ? '목표 수정' : '목표 설정'}
                </button>
              </div>
              <div
                className="core-milestone-track"
                role="progressbar"
                aria-label={`${item.name} 목표 수량 달성률`}
                aria-valuenow={Math.round(milestone.pct)}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className={`core-milestone-fill ${milestone.reached ? 'is-reached' : ''}`}
                  style={{ width: `${milestone.pct}%` }}
                />
              </div>
              <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', display: 'flex', justifyContent: 'space-between' }}>
                <span>
                  {milestone.reached
                    ? '목표 수량 달성 완료'
                    : `목표까지 ${formatQuantity(milestone.remaining, unit)} 남음`}
                </span>
                <span>{milestone.isCustom ? '사용자 지정 목표' : '자동 라운드 목표'}</span>
              </div>

              {editingKey === assetKey && (
                <div className="core-milestone-editor">
                  <input
                    type="number"
                    min="1"
                    step="any"
                    className="input-number"
                    aria-label={`${item.name} 목표 수량 입력`}
                    value={draftTarget}
                    onChange={(e) => setDraftTarget(e.target.value)}
                  />
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => handleSaveMilestone(assetKey)}>
                    저장
                  </button>
                  {milestone.isCustom && (
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleResetMilestone(assetKey)}>
                      자동 복원
                    </button>
                  )}
                </div>
              )}
            </div>

            {/* Tier 2: Cumulative Principal & Current Valuation */}
            <div className="core-qty-tier2">
              <div>
                <div className="core-qty-metric-label">누적 매수원금</div>
                <div className="core-qty-metric-val">{buyDisplay}</div>
                <div className="core-qty-metric-sub">평단 {avgDisplay}</div>
              </div>
              <div>
                <div className="core-qty-metric-label">현재 평가금액</div>
                <div className="core-qty-metric-val">{evalDisplay}</div>
                <div className="core-qty-metric-sub">현재 {currDisplay}</div>
              </div>
            </div>

            {/* Tier 3: Muted / Collapsible P&L, Dividend, FX Detail */}
            <details className="core-qty-tier3">
              <summary>
                <span>손익 · 배당 보조 정보</span>
                <span>
                  {profitDisplay} ({formatPercent(returnVal)}) ▾
                </span>
              </summary>
              <div className="core-qty-tier3-body">
                <div>
                  시세손익: {isUsdMode ? formatUSD(item.eval_profit_usd, true) : formatKRW(item.eval_profit_krw, true)}
                  {' '}({formatPercent(isUsdMode ? (item.eval_profit_pct_usd ?? item.eval_profit_pct) : item.eval_profit_pct)})
                </div>
                {hasDividend && (
                  <div>
                    누적 배당금: +{isUsdMode || isUs ? formatUSD(item.dividend_profit_usd) : formatKRW(item.dividend_profit_krw)}
                    {item.cumulative_dividend > 0
                      ? ` (${unit}당 +${isUsdMode || isUs ? formatUSD(item.cumulative_dividend) : formatKRW(item.cumulative_dividend)})`
                      : ''}
                  </div>
                )}
                {isUs && (
                  <div>
                    매입환율 {formatKRW(item.buy_fx_rate || 0)} · 주가손익{' '}
                    {isUsdMode ? formatUSD(item.profit_usd, true) : formatKRW(item.pure_stock_profit_krw, true)} · 환차손익{' '}
                    {formatKRW(item.fx_profit_krw, true)}
                  </div>
                )}
              </div>
            </details>
          </article>
        );
      })}
    </div>
  );
}
