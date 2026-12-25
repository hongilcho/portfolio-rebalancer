import React, {useState} from 'react';
import {api} from '../../utils/api';
import './AllocationSettings.css';

import {allocationGroups as groups,isUs10OpenBond,normalizeAllocationPolicy} from '../../utils/assetAllocation';
const protectedAsset = (asset, group) => {
  const ticker = String(asset.ticker || '').toUpperCase();
  const name = String(asset.name || '').toUpperCase().replaceAll(' ', '');
  if (/나스닥100|배당다우존스|CSI300|차이나H/.test(name) || ticker === 'PDBC' || group === 'commodities') return true;
  if (group === 'equity' && ticker !== 'VT') return true;
  if (group === 'us_bond' && !isUs10OpenBond(asset)) return true;
  if (/미국30년국채|30년국채/.test(name)) return true;
  if (/미국10년국채|미국채10년/.test(name) && /\(H\)|환헤지/.test(name)) return true;
  return false;
};

function suggestedGroup(asset) {
  const ticker=String(asset.ticker || '').toUpperCase(), name=String(asset.name || '').replaceAll(' ','');
  if(ticker==='PDBC')return 'gold';
  if(ticker==='M04020000')return 'gold';
  if(ticker==='VT' || /나스닥100|배당다우존스|CSI300|차이나H/.test(name))return 'equity';
  if(/미국\d*년국채|미국채|미국국채|트레저리/.test(name) || ['TLT','IEF','SHY','EDV','TMF','SGOV'].includes(ticker))return 'us_bond';
  return '';
}

function initialPolicy(assets) {
  const assignments=Object.fromEntries(assets.map(asset=>{
    const group=suggestedGroup(asset);
    return [asset.id,group?{group_id:group,allow_buy:false,allow_sell:!protectedAsset(asset,group)}:null];
  }).filter(([,entry])=>entry));
  const configured=groups.map(([id,name,target_weight])=>{
    const buy=assets.find(asset=>assignments[asset.id]?.group_id===id
      && !protectedAsset(asset,id) && asset.is_active!==false && asset.include_in_rebalance!==false && !asset.is_deposit);
    if(buy)assignments[buy.id].allow_buy=true;
    return {id,name,target_weight,buy_asset_id:buy?.id || null};
  });
  return {version:3,include_cma_cash:false,groups:configured,assignments};
}

export default function AllocationSettings({portfolioId,policy,assets,onSaved}) {
  const [draft,setDraft]=useState(()=>policy?.version?normalizeAllocationPolicy(policy):initialPolicy(assets));
  const [saving,setSaving]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState(false);
  const total=draft.groups.reduce((sum,g)=>sum+Number(g.target_weight||0),0);
  const update=change=>{setDraft(change);setSaved(false);setError('');};
  const selectBuy=(groupId,aid)=>{
    const next=structuredClone(draft);
    next.groups.find(g=>g.id===groupId).buy_asset_id=aid || null;
    for(const [id,entry] of Object.entries(next.assignments)){
      if(entry.group_id===groupId)entry.allow_buy=id===aid;
    }
    update(next);
  };
  const assign=(asset,groupId)=>{
    const next=structuredClone(draft);
    for(const group of next.groups)if(group.buy_asset_id===asset.id)group.buy_asset_id=null;
    if(groupId)next.assignments[asset.id]={group_id:groupId,allow_buy:false,allow_sell:!protectedAsset(asset,groupId)};
    else delete next.assignments[asset.id];
    update(next);
  };
  const save=async()=>{
    setSaving(true);setError('');
    try{
      const result=await api.saveAllocation(portfolioId,{policy:draft,expected_revision:policy?.revision || 0});
      setDraft(result.policy);setSaved(true);await onSaved();
    }catch(e){setError(e.message);}finally{setSaving(false);}
  };
  return <section className="section-card allocation-settings" aria-label="자산군 목표 설정">
    <h2>자산군별 목표 비중</h2>
    <p>보유 종목을 자산군으로 합산하고, 추가 투자는 각 자산군에서 선택한 상품으로 배분합니다.</p>
    <p className="allocation-total">목표 합계 <strong>{total.toFixed(1)}%</strong></p>
    <fieldset disabled={saving}>
      <div className="allocation-targets">{draft.groups.map(group=><div className="allocation-target" key={group.id}>
        <h3>{group.name}</h3>
        <label>목표비중 (%)<input type="number" className="input-text" aria-label={group.name+' 목표비중'} min="0" max="100" step="0.1"
          value={group.target_weight} onChange={e=>update({...draft,groups:draft.groups.map(g=>g.id===group.id?{...g,target_weight:Number(e.target.value)}:g)})}/></label>
        <label>신규 매수상품<select className="input-select" value={group.buy_asset_id || ''} aria-label={group.name+' 신규 매수상품'}
          onChange={e=>selectBuy(group.id,e.target.value)}>
          <option value="">매수상품 미등록</option>
          {assets.filter(a=>draft.assignments[a.id]?.group_id===group.id && !protectedAsset(a,group.id) && a.is_active!==false && a.include_in_rebalance!==false && !a.is_deposit)
            .map(a=><option key={a.id} value={a.id}>{a.name} ({a.ticker})</option>)}
        </select></label>
        {group.target_weight>0&&!group.buy_asset_id&&<p className="history-muted">목표 부족액을 표시합니다. 상품을 연결하면 매수를 계산할 수 있습니다.</p>}
        {group.id==='us_bond'&&<p className="history-muted">보유 미국 채권 전체 평가액 합산 · 신규 매수는 미국 10년 환노출 국채로 단일화 (기존 채권 자동 매도 제외)</p>}
        {group.id==='gold'&&<p className="history-muted">금과 PDBC 보유 평가액 합산 · PDBC 신규 매수·자동 매도 추천 중단</p>}
      </div>)}</div>
      <label className="history-check"><input type="checkbox" checked={draft.include_cma_cash} onChange={e=>update({...draft,include_cma_cash:e.target.checked})}/>
        CMA 예수금을 배분 기준에 포함</label>
      <p className="history-muted">기본은 CMA 제외입니다. 나머지 계좌의 원화·달러 예수금과 잔존 자산은 배분 기준에 포함합니다.</p>
      <details open={!policy?.version}><summary>종목 연결과 매매 추천 규칙</summary>
        <p className="history-muted">처음 제시된 분류를 확인해주세요. 미분류 자산은 평가액에 합산하고 매매 추천을 보류합니다.</p>
        <div className="allocation-mappings">{assets.map(asset=>{
          const entry=draft.assignments[asset.id], protectedItem=protectedAsset(asset,entry?.group_id);
          return <div className="allocation-mapping" key={asset.id}>
            <div><strong>{asset.name}</strong><small>{asset.ticker}</small></div>
            <label>자산군<select className="input-select" aria-label={asset.name+' 자산군'} value={entry?.group_id || ''} onChange={e=>assign(asset,e.target.value)}>
              <option value="">미분류 · 추천 보류</option>{groups.map(([id,name])=><option key={id} value={id}>{name}</option>)}
            </select></label>
            <div><span className="badge">{entry?.allow_buy?'신규 매수':'매수 추천 중단'}</span>
              {entry&&<label className="history-check"><input type="checkbox" disabled={protectedItem} checked={entry.allow_sell}
                onChange={e=>update({...draft,assignments:{...draft.assignments,[asset.id]:{...entry,allow_sell:e.target.checked}}})}/>자동 매도 추천 허용</label>}
            </div>
          </div>;
        })}</div>
        <p className="history-muted">매수 가능 계좌와 위험자산 분류는 6번 종목 관리의 설정을 사용합니다.</p>
      </details>
      <button type="button" className="btn btn-primary" disabled={Math.abs(total-100)>1e-6} onClick={save}>
        {saving?'저장 중…':'확인한 자산군 설정 저장'}</button>
    </fieldset>
    {(saved||policy?.saved_at)&&<p role="status">{saved?'자산군 설정을 저장했습니다.':'저장된 자산군 설정입니다.'}</p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
