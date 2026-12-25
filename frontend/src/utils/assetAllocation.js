/** Shared display/calculation basis; changing a view never writes a journal. */
export const allocationGroups = [
  ['equity', '주식', 60],
  ['us_bond', '미국채권', 30],
  ['gold', '금(대체투자)', 10],
];

const LEGACY_BOND_IDS = new Set(['us10_open', 'us10_hedged', 'us30_open']);

export function isUs10OpenBond(asset) {
  const name = String(asset?.name || '').toUpperCase().replaceAll(' ', '');
  const hedged = /\(H\)|환헤지/.test(name);
  const tenYear = /미국10년국채|미국채10년|10년국채/.test(name);
  return tenYear && !hedged;
}

export function normalizeAllocationPolicy(policy) {
  const result = structuredClone(policy);
  if (result.version === 1) {
    result.groups = result.groups.filter(g => g.id !== 'commodities');
    for (const entry of Object.values(result.assignments || {})) {
      if (entry.group_id === 'commodities') entry.group_id = 'gold';
    }
    result.version = 2;
  }
  if (result.version === 2) {
    const bondGroups = (result.groups || []).filter(g => LEGACY_BOND_IDS.has(g.id));
    if (bondGroups.length > 0) {
      const bondWeight = Number(bondGroups.reduce((sum, g) => sum + Number(g.target_weight || 0), 0).toFixed(6));
      const open10 = bondGroups.find(g => g.id === 'us10_open');
      const bondBuy = open10?.buy_asset_id ?? null;
      const equity = result.groups.find(g => g.id === 'equity');
      const gold = result.groups.find(g => g.id === 'gold');
      const merged = [];
      if (equity) merged.push(equity);
      merged.push({ id: 'us_bond', name: '미국채권', target_weight: bondWeight, buy_asset_id: bondBuy });
      if (gold) merged.push({ ...gold, name: '금(대체투자)' });
      result.groups = merged;
      for (const [aid, entry] of Object.entries(result.assignments || {})) {
        if (LEGACY_BOND_IDS.has(entry.group_id)) {
          entry.group_id = 'us_bond';
          if (bondBuy && String(aid) === String(bondBuy)) {
            entry.allow_buy = true;
          } else {
            entry.allow_buy = false;
            entry.allow_sell = false;
          }
        }
      }
    }
    result.version = 3;
  }
  for (const group of result.groups || []) {
    if (group.id === 'gold') group.name = '금(대체투자)';
    if (group.id === 'us_bond') group.name = '미국채권';
  }
  return result;
}

export function readIncludeDeposits() {
  try {return JSON.parse(sessionStorage.getItem('dashboard_include_deposits') ?? 'true')!==false;}
  catch {return true;}
}
export function rememberIncludeDeposits(value) {
  try {sessionStorage.setItem('dashboard_include_deposits',JSON.stringify(value));}
  catch { /* The view remains usable without storage. */ }
}
export function allocationView(dashboard) {
  return dashboard.allocation;
}
