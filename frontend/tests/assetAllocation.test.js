import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createServer} from 'vite';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));

test('group targets unify US bonds to 30% with only 10Y unhedged buyable and legacy bonds protected',async()=>{
  const server=await createServer({root,server:{middlewareMode:true},appType:'custom'});
  try{
    const {default:Settings}=await server.ssrLoadModule('/src/components/Tab2Weights/AllocationSettings.jsx');
    const assets=[
      {id:'vt',ticker:'VT',name:'뱅가드 세계 주식 ETF',is_active:true},
      {id:'old',ticker:'QA',name:'KODEX 미국나스닥100',is_active:true},
      {id:'ten',ticker:'476760',name:'ACE 미국10년국채액티브',is_active:true},
      {id:'thirty',ticker:'453850',name:'ACE 미국30년국채액티브',is_active:true},
      {id:'hedged',ticker:'453860',name:'ACE 미국10년국채액티브(H)',is_active:true},
      {id:'pdbc',ticker:'PDBC',name:'INVESCO 원자재 파생 ETF',is_active:true},
    ];
    const html=renderToStaticMarkup(React.createElement(Settings,{portfolioId:'future',assets,onSaved:()=>{}}));
    assert.match(html,/value="60"/);
    assert.match(html,/value="30"/);
    assert.match(html,/value="10"/);
    assert.doesNotMatch(html,/미국 10년 국채 · 환헤지|미국 30년 국채/);
    assert.match(html,/목표 합계/);
    assert.match(html,/기본은 CMA 제외/);
    assert.match(html,/보유 미국 채권 전체 평가액 합산/);
    // The only selectable equity buy product is VT.
    const eqSelect=html.match(/<select[^>]*aria-label="주식 신규 매수상품"[\s\S]*?<\/select>/)[0];
    assert.match(eqSelect,/VT/);
    assert.doesNotMatch(eqSelect,/나스닥|PDBC/);
    // The only selectable US bond buy product is 10Y unhedged.
    const bondSelect=html.match(/<select[^>]*aria-label="미국채권 신규 매수상품"[\s\S]*?<\/select>/)[0];
    assert.match(bondSelect,/ACE 미국10년국채액티브 \(476760\)/);
    assert.doesNotMatch(bondSelect,/30년국채|\(H\)/);
    const rows=html.match(/<div class="allocation-mapping">[\s\S]*?<\/div><\/div>/g)||[];
    const protectedRows=rows.filter(row=>/나스닥|PDBC|30년국채|\(H\)/.test(row));
    assert.equal(protectedRows.length,4);
    assert.ok(protectedRows.every(row=>/type="checkbox" disabled=""/.test(row)));
  }finally{await server.close();}
});

test('group overview preserves 3-group order and shows merged legacy bond holdings',async()=>{
  const server=await createServer({root,server:{middlewareMode:true},appType:'custom'});
  try{
    const {default:Overview}=await server.ssrLoadModule('/src/components/common/AllocationOverview.jsx');
    const row=(id,name,target,current,members=[])=>({asset_id:'group:'+id,group_id:id,name,
      target_weight_pct:target,weight_pct:current,drift_pct:current-target,members});
    const groups=[
      row('equity','주식',60,55),
      row('us_bond','미국채권',30,18,[
        {asset_id:'ten',name:'ACE 미국10년국채액티브',eval_amount:130,allow_buy:true,allow_sell:true},
        {asset_id:'thirty',name:'ACE 미국30년국채액티브',eval_amount:50,allow_buy:false,allow_sell:false},
      ]),
      row('gold','금(대체투자)',10,27,
        [{asset_id:'pdbc',name:'PDBC',eval_amount:100,allow_buy:false,allow_sell:false}]),
    ];
    const html=renderToStaticMarkup(React.createElement(Overview,{data:{
      total_value:1000,cash_value:0,include_cma_cash:false,groups}}));
    assert.ok(html.indexOf('주식')<html.indexOf('미국채권'));
    assert.ok(html.indexOf('미국채권')<html.indexOf('금(대체투자)'));
    assert.match(html,/미달 −12.0%p/);
    assert.match(html,/자동 매도 제외/);
    assert.match(html,/기존 보유 · 매수 중단/);
  }finally{await server.close();}
});


test('deposit visibility toggle never changes basis and v1/v2 policies normalize to v3',async()=>{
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
    const oldPolicy={
      version:1,
      groups:[
        {id:'equity',name:'주식',target_weight:60,buy_asset_id:'vt'},
        {id:'us10_open',name:'미국 10년 국채 · 환노출',target_weight:13,buy_asset_id:'ten'},
        {id:'us10_hedged',name:'미국 10년 국채 · 환헤지',target_weight:12,buy_asset_id:null},
        {id:'us30_open',name:'미국 30년 국채 · 환노출',target_weight:5,buy_asset_id:'thirty'},
        {id:'gold',name:'금',target_weight:10,buy_asset_id:'gold'},
        {id:'commodities',name:'원자재',target_weight:0,buy_asset_id:null},
      ],
      assignments:{
        pdbc:{group_id:'commodities',allow_buy:false,allow_sell:false},
        ten:{group_id:'us10_open',allow_buy:true,allow_sell:true},
        thirty:{group_id:'us30_open',allow_buy:true,allow_sell:true},
      },
    };
    const normalized=normalizeAllocationPolicy(oldPolicy);
    assert.equal(normalized.version,3);
    assert.equal(normalized.groups.length,3);
    assert.deepEqual(normalized.groups.map(g=>[g.id,g.name,g.target_weight,g.buy_asset_id]),[
      ['equity','주식',60,'vt'],
      ['us_bond','미국채권',30,'ten'],
      ['gold','금(대체투자)',10,'gold'],
    ]);
    assert.equal(normalized.assignments.pdbc.group_id,'gold');
    assert.equal(normalized.assignments.ten.group_id,'us_bond');
    assert.equal(normalized.assignments.ten.allow_buy,true);
    assert.equal(normalized.assignments.thirty.group_id,'us_bond');
    assert.equal(normalized.assignments.thirty.allow_buy,false);
    assert.equal(normalized.assignments.thirty.allow_sell,false);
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
