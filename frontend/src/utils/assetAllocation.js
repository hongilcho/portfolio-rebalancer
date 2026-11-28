/** Shared display/calculation basis; changing a view never writes a journal. */
export const allocationGroups = [
  ['equity','주식',60],['us10_open','미국 10년 국채 · 환노출',13],
  ['us10_hedged','미국 10년 국채 · 환헤지',12],['us30_open','미국 30년 국채 · 환노출',5],
  ['gold','금(대체투자)',10],
];

export function normalizeAllocationPolicy(policy) {
  const result=structuredClone(policy);
  if(result.version===1) {
    result.groups=result.groups.filter(g=>g.id!=='commodities');
    for(const entry of Object.values(result.assignments)) {
      if(entry.group_id==='commodities')entry.group_id='gold';
    }
    result.version=2;
  }
  for(const group of result.groups)if(group.id==='gold')group.name='금(대체투자)';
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
