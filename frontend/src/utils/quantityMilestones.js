/**
 * 핵심 적립 자산 수량 마일스톤 유틸리티 (quantityMilestones.js)
 * =============================================================
 * 현재 보유 수량 기준 다음 라운드 목표 수량 자동 산출 및
 * localStorage 기반 사용자 지정 목표 수량 저장/복원을 담당합니다.
 */

export const MILESTONE_STORAGE_KEY = 'portfolio_qty_milestones';

export const MILESTONE_LADDER = [
  1, 5, 10, 25, 50, 100, 150, 200, 300, 500, 750,
  1000, 1500, 2000, 2500, 3000, 5000, 7500, 10000,
];

/**
 * 현재 수량보다 엄격히 큰(step > qty) 다음 라운드 목표 수량을 반환합니다.
 * 예: 0 -> 10, 0.4 -> 1, 84 -> 100, 25 -> 50, 1156 -> 1500
 */
export function computeAutoMilestone(quantity) {
  const qty = Math.max(0, Number(quantity) || 0);
  if (qty <= 0) return 10;
  const ladder = qty < 1 ? MILESTONE_LADDER : MILESTONE_LADDER.filter((step) => step >= 10);
  for (const step of ladder) {
    if (step > qty) return step;
  }
  return (Math.floor(qty / 2500) + 1) * 2500;
}

export function milestoneStorageKeyForAsset(item) {
  if (!item) return '';
  const ticker = String(item.ticker || '').trim();
  if (ticker) return ticker;
  return String(item.asset_id || item.name || '').trim();
}

export function readCustomMilestones(storage = globalThis.localStorage) {
  try {
    const raw = storage?.getItem?.(MILESTONE_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    const cleaned = {};
    for (const [key, val] of Object.entries(parsed)) {
      const num = Number(val);
      if (key && Number.isFinite(num) && num > 0) {
        cleaned[key] = num;
      }
    }
    return cleaned;
  } catch {
    return {};
  }
}

export function saveCustomMilestone(assetKey, targetValue, storage = globalThis.localStorage) {
  const key = String(assetKey || '').trim();
  if (!key) return readCustomMilestones(storage);
  const current = readCustomMilestones(storage);
  const num = Number(targetValue);
  if (targetValue == null || targetValue === '' || !Number.isFinite(num) || num <= 0) {
    delete current[key];
  } else {
    current[key] = num;
  }
  try {
    storage?.setItem?.(MILESTONE_STORAGE_KEY, JSON.stringify(current));
  } catch {
    // Ignore storage quota or private mode errors
  }
  return current;
}

export function resolveQuantityMilestone(quantity, customTarget = null) {
  const qty = Math.max(0, Number(quantity) || 0);
  const customNum = Number(customTarget);
  const isCustom = customTarget != null && customTarget !== '' && Number.isFinite(customNum) && customNum > 0;
  const target = isCustom ? customNum : computeAutoMilestone(qty);
  const rawPct = target > 0 ? (qty / target) * 100 : 0;
  const pct = Math.min(100, Math.max(0, rawPct));
  const remaining = Math.max(0, Number((target - qty).toFixed(4)));
  return {
    current: qty,
    target,
    pct,
    remaining,
    isCustom,
    reached: target > 0 && qty >= target,
  };
}
