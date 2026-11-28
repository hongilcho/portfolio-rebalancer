import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createServer} from 'vite';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));

test('group targets, unmapped hedge product and protected holdings remain explicit',async()=>{
  const server=await createServer({root,server:{middlewareMode:true},appType:'custom'});
  try{
    const {default:Settings}=await server.ssrLoadModule('/src/components/Tab2Weights/AllocationSettings.jsx');
    const assets=[
      {id:'vt',ticker:'VT',name:'뱅가드 세계 주식 ETF',is_active:true},
      {id:'old',ticker:'QA',name:'KODEX 미국나스닥100',is_active:true},
      {id:'pdbc',ticker:'PDBC',name:'INVESCO 원자재 파생 ETF',is_active:true},
    ];
    const html=renderToStaticMarkup(React.createElement(Settings,{portfolioId:'future',assets,onSaved:()=>{}}));
    assert.match(html,/value="60"/);
    assert.match(html,/value="13"/);
    assert.match(html,/value="12"/);
    assert.match(html,/value="5"/);
    assert.match(html,/value="10"/);
    assert.match(html,/목표 합계/);
    assert.match(html,/목표 부족액을 표시합니다/);
    assert.match(html,/기본은 CMA 제외/);
    assert.match(html,/보유 평가액 합산/);
    // The only selectable equity buy product is VT.
    const buySelect=html.match(/<select[^>]*aria-label="주식 신규 매수상품"[\s\S]*?<\/select>/)[0];
    assert.match(buySelect,/VT/);
    assert.doesNotMatch(buySelect,/나스닥|PDBC/);
    const stopped=html.match(/<div class="allocation-mapping">[\s\S]*?<\/div><\/div>/g)||[];
    assert.equal(stopped.filter(row=>row.includes('나스닥')||row.includes('PDBC')).length,2);
    assert.ok(stopped.filter(row=>row.includes('나스닥')||row.includes('PDBC')).every(row=>/type="checkbox" disabled=""/.test(row)));
  }finally{await server.close();}
});

test('group overview preserves target order and shows included residual holdings',async()=>{
  const server=await createServer({root,server:{middlewareMode:true},appType:'custom'});
  try{
    const {default:Overview}=await server.ssrLoadModule('/src/components/common/AllocationOverview.jsx');
    const row=(id,name,target,current,members=[])=>({asset_id:'group:'+id,group_id:id,name,
      target_weight_pct:target,weight_pct:current,drift_pct:current-target,members});
    const groups=[row('equity','주식',60,55),row('us10_open','10년 환노출',13,13),
      row('us10_hedged','10년 환헤지',12,0),row('us30_open','30년 환노출',5,5),
      row('gold','금(대체투자)',10,27,
        [{asset_id:'pdbc',name:'PDBC',eval_amount:100,allow_buy:false,allow_sell:false}])];
    const html=renderToStaticMarkup(React.createElement(Overview,{data:{
      total_value:1000,cash_value:0,include_cma_cash:false,groups}}));
    assert.ok(html.indexOf('주식')<html.indexOf('10년 환노출'));
    assert.ok(html.indexOf('10년 환헤지')<html.indexOf('30년 환노출'));
    assert.match(html,/미달 −12.0%p/);
    assert.match(html,/자동 매도 제외/);
    assert.match(html,/기존 보유 · 매수 중단/);
  }finally{await server.close();}
});


test('deposit visibility toggle never changes the allocation basis',async()=>{
  const {readIncludeDeposits,rememberIncludeDeposits,allocationView,normalizeAllocationPolicy}=await import('../src/utils/assetAllocation.js');
  const old=globalThis.sessionStorage;
  const store=new Map();
  globalThis.sessionStorage={getItem:key=>store.get(key)??null,setItem:(key,value)=>store.set(key,value)};
  try{
    assert.equal(readIncludeDeposits(),true);
    rememberIncludeDeposits(false);
    assert.equal(readIncludeDeposits(),false);
    const data={allocation:{total_value:1000}};
    assert.equal(allocationView(data).total_value,1000);
    rememberIncludeDeposits(true);
    assert.equal(allocationView(data).total_value,1000);
    const oldPolicy={version:1,groups:[{id:'gold',name:'금',target_weight:10},{id:'commodities',target_weight:0}],
      assignments:{pdbc:{group_id:'commodities',allow_buy:false,allow_sell:false}}};
    const normalized=normalizeAllocationPolicy(oldPolicy);
    assert.equal(normalized.groups.length,1);
    assert.equal(normalized.groups[0].name,'금(대체투자)');
    assert.equal(normalized.assignments.pdbc.group_id,'gold');
    assert.equal(normalized.assignments.pdbc.allow_sell,false);
    assert.equal(oldPolicy.assignments.pdbc.group_id,'commodities');
  }finally{if(old===undefined)delete globalThis.sessionStorage;else globalThis.sessionStorage=old;}
});

test('allocation graph hides unclassified rows and explains deposit exclusion',async()=>{
  const server=await createServer({root,server:{middlewareMode:true},appType:'custom'});
  try{
    const {default:Overview}=await server.ssrLoadModule('/src/components/common/AllocationOverview.jsx');
    const groups=[
      {asset_id:'group:gold',group_id:'gold',name:'금(대체투자)',target_weight_pct:10,weight_pct:8,drift_pct:-2,members:[]},
      {asset_id:'group:unmapped',group_id:'unmapped',name:'미분류 자산',target_weight_pct:0,weight_pct:0,drift_pct:0,members:[]},
    ];
    const html=renderToStaticMarkup(React.createElement(Overview,{data:{total_value:1000,cash_value:0,
      include_cma_cash:false,include_deposits:false,groups}}));
    assert.match(html,/금\(대체투자\)/);
    assert.doesNotMatch(html,/미분류 자산/);
    assert.match(html,/예금은 표시 여부와 관계없이 비중 계산에서 제외/);
  }finally{await server.close();}
});
