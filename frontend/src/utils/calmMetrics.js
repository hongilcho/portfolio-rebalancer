/**
 * 장기 적립식 투자 마인드셋 (Calm / Accumulation-First UI) 지표 유틸리티
 * =======================================================================
 * 백엔드 API 응답(dashboard bundle / overview summary)을 변경하지 않고
 * 프론트엔드에서 뷰 모드 상태, 행동 중심 리밸런싱 괴리 분류, 절세 계좌 한도 달성률,
 * 다음 최우선 매수 자산 및 보유 자산 이원화(핵심 적립 vs 기존 보유)를 계산합니다.
 */

export const VIEW_MODE_STORAGE_KEY = 'portfolio_view_mode';
export const OVERVIEW_CRYPTO_STORAGE_KEY = 'overview_include_crypto';
export const DRIFT_BALANCED_THRESHOLD_PCT = 2.0;

export function readInitialViewMode(storage = globalThis.localStorage) {
  try {
    const saved = storage?.getItem?.(VIEW_MODE_STORAGE_KEY);
    return saved === 'detailed' ? 'detailed' : 'calm';
  } catch {
    return 'calm';
  }
}

export function rememberViewMode(mode, storage = globalThis.localStorage) {
  const normalized = mode === 'detailed' ? 'detailed' : 'calm';
  try {
    storage?.setItem?.(VIEW_MODE_STORAGE_KEY, normalized);
  } catch {
    // Ignore storage failures
  }
  return normalized;
}

export function readInitialOverviewCrypto(storage = globalThis.localStorage) {
  try {
    const saved = storage?.getItem?.(OVERVIEW_CRYPTO_STORAGE_KEY);
    if (saved === 'true') return true;
    if (saved === 'false') return false;
    return false;
  } catch {
    return false;
  }
}

export function rememberOverviewCrypto(includeCrypto, storage = globalThis.localStorage) {
  const next = Boolean(includeCrypto);
  try {
    storage?.setItem?.(OVERVIEW_CRYPTO_STORAGE_KEY, String(next));
  } catch {
    // Ignore storage failures
  }
  return next;
}

/**
 * 괴리도(%p)를 손익 색상이 아닌 행동 중심 상태로 분류합니다.
 * - 부족 (drift < -2%p): 매수 우선 (차분한 인디고/틸)
 * - 정상 (|drift| <= 2%p): 정상 범위 (에메랄드 그린)
 * - 초과 (drift > +2%p): 추가 매수 보류 / 자연 희석 (뉴트럴 그레이)
 */
export function classifyDriftAction(driftPct, threshold = DRIFT_BALANCED_THRESHOLD_PCT) {
  const drift = Number(driftPct);
  if (driftPct == null || !Number.isFinite(drift)) {
    return {
      status: 'unknown',
      actionClass: 'is-action-unknown',
      badge: '비중 확인 필요',
      guide: '목표 비중이 설정되지 않았습니다',
    };
  }
  if (Math.abs(drift) <= threshold) {
    return {
      status: 'balanced',
      actionClass: 'is-action-balanced',
      badge: '정상 (±2%p 이내)',
      guide: '목표 비중 균형 유지 중',
    };
  }
  if (drift < -threshold) {
    return {
      status: 'under',
      actionClass: 'is-action-under',
      badge: '매수 우선 · 부족',
      guide: '신규 적립금 우선 투입 대상',
    };
  }
  return {
    status: 'over',
    actionClass: 'is-action-over',
    badge: '초과 · 매수 보류',
    guide: '매도 없이 신규 적립으로 자연 희석',
  };
}

function normalizeTaxAccountKind(accountType = '') {
  const upper = String(accountType || '').trim().toUpperCase();
  if (upper.includes('ISA')) return { kind: 'ISA', label: 'ISA', order: 1 };
  if (upper.includes('연금')) return { kind: 'PENSION', label: '연금저축', order: 2 };
  if (upper.includes('IRP')) return { kind: 'IRP', label: 'IRP', order: 3 };
  return null;
}

/**
 * 계좌 요약 목록에서 올해 절세 계좌(ISA · 연금저축 · IRP) 납입 진행률과
 * 올해 전체 계좌 누적 납입 원금(principal_val)을 집계합니다.
 */
export function summarizeTaxAdvantagedLimits(accounts = []) {
  const list = Array.isArray(accounts) ? accounts : [];
  let totalPrincipalKrw = 0;
  const taxItems = [];

  for (const acc of list) {
    if (!acc || acc.account_type === '정기예금') continue;
    const principal = Math.max(
      0,
      Number(acc.principal_val ?? acc.tax_limits?.current_year_deposit_krw ?? 0) || 0
    );
    totalPrincipalKrw += principal;

    const deposited = Math.max(
      0,
      Number(acc.current_year_deposit ?? acc.tax_limits?.current_year_deposit_krw ?? acc.principal_val ?? 0) || 0
    );

    const kindMeta = normalizeTaxAccountKind(acc.account_type);
    const annualLimit = Math.max(0, Number(acc.annual_limit ?? acc.tax_limits?.annual_limit_krw ?? 0) || 0);
    const taxLimit = Math.max(0, Number(acc.tax_limit ?? acc.tax_limits?.tax_deduction_limit_krw ?? 0) || 0);
    const exhausted = Boolean(acc.is_limit_exhausted ?? acc.tax_limits?.is_limit_exhausted);

    if (!kindMeta && annualLimit <= 0 && taxLimit <= 0) continue;

    const effectiveCap = annualLimit > 0 ? annualLimit : taxLimit;
    const rawPct = acc.annual_limit_pct != null && annualLimit > 0
      ? Number(acc.annual_limit_pct) * 100
      : effectiveCap > 0
        ? (deposited / effectiveCap) * 100
        : 0;
    const pct = exhausted ? 100 : Math.min(100, Math.max(0, Number.isFinite(rawPct) ? rawPct : 0));
    const cappedPaid = effectiveCap > 0
      ? (exhausted ? effectiveCap : Math.min(effectiveCap, deposited))
      : deposited;
    const remainingKrw = exhausted
      ? 0
      : effectiveCap > 0
        ? Math.max(0, Math.round(effectiveCap - deposited))
        : null;

    taxItems.push({
      id: String(acc.id || acc.account_id || acc.account_alias || taxItems.length),
      kind: kindMeta?.kind || 'TAX',
      label: kindMeta?.label || String(acc.account_type || '절세계좌'),
      order: kindMeta?.order ?? 9,
      alias: acc.account_alias || kindMeta?.label || '절세계좌',
      depositedKrw: Math.round(deposited),
      cappedPaidKrw: Math.round(cappedPaid),
      limitKrw: Math.round(effectiveCap),
      annualLimitKrw: Math.round(annualLimit),
      taxLimitKrw: Math.round(taxLimit),
      remainingKrw,
      pct,
      exhausted: exhausted || (effectiveCap > 0 && deposited >= effectiveCap),
    });
  }

  taxItems.sort((a, b) => a.order - b.order || a.alias.localeCompare(b.alias, 'ko'));

  const totalLimitKrw = taxItems.reduce((sum, item) => sum + item.limitKrw, 0);
  const totalCappedPaidKrw = taxItems.reduce((sum, item) => sum + item.cappedPaidKrw, 0);
  const totalDepositedTaxKrw = taxItems.reduce((sum, item) => sum + item.depositedKrw, 0);
  const overallPct = totalLimitKrw > 0
    ? Math.min(100, (totalCappedPaidKrw / totalLimitKrw) * 100)
    : 0;
  const remainingTotalKrw = Math.max(0, totalLimitKrw - totalCappedPaidKrw);

  return {
    hasTaxAccounts: taxItems.length > 0 && totalLimitKrw > 0,
    items: taxItems,
    totalLimitKrw,
    totalCappedPaidKrw,
    totalDepositedTaxKrw,
    remainingTotalKrw,
    overallPct,
    totalPrincipalKrw: Math.round(totalPrincipalKrw),
  };
}

/**
 * allocation(그룹 배분) 또는 개별 종목 비중 목록에서
 * diff_krw(현재 평가액 - 목표 평가액)가 가장 부족한 최우선 매수 대상을 도출합니다.
 */
export function resolvePriorityBuyTarget({ allocation = null, weightDriftAssets = null, totalBaseKrw = 0 } = {}) {
  if (allocation && Array.isArray(allocation.groups)) {
    const totalVal = Math.max(0, Number(allocation.total_value) || 0);
    const candidates = allocation.groups
      .filter((g) => g && g.group_id !== 'unmapped' && Number(g.target_weight_pct) > 0)
      .map((g) => {
        const evalKrw = Number(g.eval_amount) || 0;
        const targetPct = Number(g.target_weight_pct) || 0;
        const currentPct = Number(g.weight_pct) || 0;
        const driftPct = g.drift_pct != null && Number.isFinite(Number(g.drift_pct))
          ? Number(g.drift_pct)
          : currentPct - targetPct;
        const targetKrw = totalVal * (targetPct / 100);
        const diffKrw = Math.round(evalKrw - targetKrw);
        const buyableMembers = (g.members || []).filter((m) => m && m.allow_buy !== false);
        return {
          mode: 'GROUPS',
          id: g.group_id,
          name: g.name,
          targetWeightPct: targetPct,
          currentWeightPct: currentPct,
          driftPct,
          evalKrw: Math.round(evalKrw),
          targetKrw: Math.round(targetKrw),
          diffKrw,
          shortfallKrw: Math.max(0, -diffKrw),
          buyableNames: buyableMembers.map((m) => m.name).filter(Boolean),
          action: classifyDriftAction(driftPct),
        };
      });

    if (candidates.length === 0) return null;
    const sorted = [...candidates].sort((a, b) => a.diffKrw - b.diffKrw || a.driftPct - b.driftPct);
    const top = sorted[0];
    const allBalanced = candidates.every((c) => Math.abs(c.driftPct) <= DRIFT_BALANCED_THRESHOLD_PCT);
    return {
      mode: 'GROUPS',
      hasShortfall: top.diffKrw < 0,
      allBalanced,
      primary: top,
      underweightList: sorted.filter((c) => c.diffKrw < 0),
      groups: candidates,
    };
  }

  if (Array.isArray(weightDriftAssets) && weightDriftAssets.length > 0) {
    const targetRows = weightDriftAssets.filter((item) => !item.is_deposit && Number(item.target_weight_pct) > 0);
    if (targetRows.length === 0) return null;
    const inferredBase = Number(totalBaseKrw) > 0
      ? Number(totalBaseKrw)
      : weightDriftAssets.reduce((sum, item) => sum + (Number(item.eval_amount) || 0), 0);

    const candidates = targetRows.map((item) => {
      const evalKrw = Number(item.eval_amount) || 0;
      const targetPct = Number(item.target_weight_pct) || 0;
      const currentPct = Number(item.weight_pct) || 0;
      const driftPct = item.drift_pct != null && Number.isFinite(Number(item.drift_pct))
        ? Number(item.drift_pct)
        : currentPct - targetPct;
      const targetKrw = inferredBase * (targetPct / 100);
      const diffKrw = Math.round(evalKrw - targetKrw);
      return {
        mode: 'ASSETS',
        id: String(item.asset_id),
        name: item.name,
        ticker: item.ticker || '',
        targetWeightPct: targetPct,
        currentWeightPct: currentPct,
        driftPct,
        evalKrw: Math.round(evalKrw),
        targetKrw: Math.round(targetKrw),
        diffKrw,
        shortfallKrw: Math.max(0, -diffKrw),
        buyableNames: [item.name],
        action: classifyDriftAction(driftPct),
      };
    });

    const sorted = [...candidates].sort((a, b) => a.diffKrw - b.diffKrw || a.driftPct - b.driftPct);
    const top = sorted[0];
    const allBalanced = candidates.every((c) => Math.abs(c.driftPct) <= DRIFT_BALANCED_THRESHOLD_PCT);
    return {
      mode: 'ASSETS',
      hasShortfall: top.diffKrw < 0,
      allBalanced,
      primary: top,
      underweightList: sorted.filter((c) => c.diffKrw < 0),
      groups: candidates,
    };
  }

  return null;
}

/**
 * 보유 종목을 적립식 뷰의 3계층으로 분리합니다:
 * 1) coreAssets: 신규 매수 가능 핵심 적립 자산 ('매수 가능' 또는 비그룹 목표비중 자산)
 * 2) legacyAssets: 자연 희석 중인 기존 보유 자산 ('기존 보유' 또는 목표비중 0/제외 자산)
 * 3) depositAssets: 정기예금 자산 (is_deposit === true)
 */
export function partitionHoldingsForCalmView(items = [], hasGroupAllocation = false) {
  const coreAssets = [];
  const legacyAssets = [];
  const depositAssets = [];

  for (const item of items || []) {
    if (!item) continue;
    if (item.is_deposit) {
      depositAssets.push(item);
      continue;
    }
    const status = String(item.allocation_trade_status || '').trim();
    if (status === '매수 가능') {
      coreAssets.push(item);
    } else if (status === '기존 보유') {
      legacyAssets.push(item);
    } else if (hasGroupAllocation) {
      // 그룹 배분 포트폴리오에서 미분류 종목은 기존 보유 아코디언으로 안전하게 묶음
      legacyAssets.push(item);
    } else if (item.include_in_rebalance !== false && (item.target_weight_pct == null || Number(item.target_weight_pct) > 0)) {
      coreAssets.push(item);
    } else {
      legacyAssets.push(item);
    }
  }

  // 만약 모든 비예금 종목이 legacy로만 분류된 예외 포트폴리오라면 빈 카드 화면 대신 core로 노출
  if (coreAssets.length === 0 && legacyAssets.length > 0 && !hasGroupAllocation) {
    return {
      coreAssets: legacyAssets,
      legacyAssets: [],
      depositAssets,
    };
  }

  return { coreAssets, legacyAssets, depositAssets };
}

function roundEquilibriumQuantity(value, referenceQty = 0) {
  const safe = Math.max(0, Number(value) || 0);
  if (safe > 0 && safe < 10 && (!Number.isInteger(Number(referenceQty)) || safe < 1)) {
    return Number(safe.toFixed(1));
  }
  return Math.round(safe);
}

/**
 * 핵심 적립 자산의 '목표 비중 달성 기준 균형 수량'을 계산합니다 (방안 B).
 * 임의의 50/100 라운드 넘버가 아니라 포트폴리오 배분 총자산과 목표 비중(그룹 또는 종목)으로부터
 * 현재가 기준 적정 균형 수량과 추가 적립 여력(+N주) 또는 매수 보류 상태를 도출합니다.
 */
export function computeTargetEquilibriumQuantity(item, { allocation = null, totalBaseKrw = 0 } = {}) {
  if (!item || item.is_deposit) return null;
  const currentQty = Math.max(0, Number(item.quantity) || 0);
  const evalKrw = Math.max(0, Number(item.eval_amount) || 0);
  const rawPrice = Number(item.current_price) || 0;
  const unitPriceKrw = rawPrice > 0 ? rawPrice : (currentQty > 0 ? evalKrw / currentQty : 0);
  if (unitPriceKrw <= 0) return null;

  if (allocation && Array.isArray(allocation.groups) && item.allocation_group_id) {
    const group = allocation.groups.find((g) => g && g.group_id === item.allocation_group_id);
    const totalVal = Math.max(0, Number(allocation.total_value) || 0);
    const targetWeightPct = Number(group?.target_weight_pct) || 0;
    if (!group || totalVal <= 0 || targetWeightPct <= 0) return null;

    const currentWeightPct = Number(group.weight_pct) || 0;
    const driftPct = group.drift_pct != null && Number.isFinite(Number(group.drift_pct))
      ? Number(group.drift_pct)
      : currentWeightPct - targetWeightPct;
    const groupTargetKrw = totalVal * (targetWeightPct / 100);
    const groupEvalKrw = Number(group.eval_amount) || 0;
    const groupGapKrw = groupTargetKrw - groupEvalKrw; // > 0: 부족(매수 필요), < 0: 초과

    const buyableMembers = (group.members || []).filter((m) => m && m.allow_buy !== false);
    let shareRatio = 1;
    if (buyableMembers.length > 1) {
      const totalBuyableEval = buyableMembers.reduce((sum, m) => sum + (Number(m.eval_amount) || 0), 0);
      shareRatio = totalBuyableEval > 0 ? evalKrw / totalBuyableEval : 1 / buyableMembers.length;
    }

    const assetGapKrw = Math.round(groupGapKrw * shareRatio);
    const rawEquilibriumQty = Math.max(0, currentQty + assetGapKrw / unitPriceKrw);
    const equilibriumQty = roundEquilibriumQuantity(rawEquilibriumQty, currentQty);
    const deltaQty = Number((equilibriumQty - currentQty).toFixed(4));
    const action = classifyDriftAction(driftPct);
    const progressPct = equilibriumQty > 0
      ? Math.min(100, Math.max(0, (currentQty / equilibriumQty) * 100))
      : 100;

    return {
      mode: 'GROUPS',
      scopeName: group.name,
      targetWeightPct,
      currentWeightPct,
      driftPct,
      gapKrw: assetGapKrw,
      currentQty,
      equilibriumQty,
      deltaQty,
      progressPct,
      action,
    };
  }

  const targetWeightPct = Number(item.target_weight_pct) || 0;
  if (item.include_in_rebalance === false || targetWeightPct <= 0 || Number(totalBaseKrw) <= 0) {
    return null;
  }

  const currentWeightPct = Number(item.weight_pct) || 0;
  const driftPct = item.drift_pct != null && Number.isFinite(Number(item.drift_pct))
    ? Number(item.drift_pct)
    : currentWeightPct - targetWeightPct;
  const targetKrw = Number(totalBaseKrw) * (targetWeightPct / 100);
  const assetGapKrw = Math.round(targetKrw - evalKrw);
  const rawEquilibriumQty = Math.max(0, currentQty + assetGapKrw / unitPriceKrw);
  const equilibriumQty = roundEquilibriumQuantity(rawEquilibriumQty, currentQty);
  const deltaQty = Number((equilibriumQty - currentQty).toFixed(4));
  const action = classifyDriftAction(driftPct);
  const progressPct = equilibriumQty > 0
    ? Math.min(100, Math.max(0, (currentQty / equilibriumQty) * 100))
    : 100;

  return {
    mode: 'ASSETS',
    scopeName: item.name,
    targetWeightPct,
    currentWeightPct,
    driftPct,
    gapKrw: assetGapKrw,
    currentQty,
    equilibriumQty,
    deltaQty,
    progressPct,
    action,
  };
}
