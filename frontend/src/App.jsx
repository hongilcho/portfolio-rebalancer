import {performanceViewActive} from './utils/viewLoading';
/**
 * 포트폴리오 리밸런서 메인 루트 컴포넌트 (App.jsx)
 * =================================================
 * 전역 상태 관리, 테마 전환, 포트폴리오 선택, 세션 스토리지 캐시 복원,
 * 단일 번들 데이터 로딩 및 탭 네비게이션을 총괄하는 최상위 컴포넌트입니다.
 * 
 * 주요 기능:
 * 1. 단일 번들 로딩(loadAllData):
 *    - 포트폴리오 전환 또는 새로고침 시 1회의 API 호출로 전체 현황 일괄 수신
 * 2. 0초 반응성 세션 캐시:
 *    - 브라우저 sessionStorage를 활용하여 포트폴리오 전환 즉시 이전 대시보드를 렌더링
 * 3. 8대 핵심 탭 네비게이션:
 *    - 1. 포트폴리오 현황 (DashboardTab)
 *    - 2. 계좌 현황 및 한도 (AccountsTab)
 *    - 3. 목표 비중 설정 (WeightsTab)
 *    - 4. 리밸런싱 전략 (RebalanceTab)
 *    - 5. 매매 및 입출금 기록 (HistoryTab)
 *    - 6. 계좌 마스터 관리 (SettingsTab)
 *    - 7. 분석 및 확인 (AnalysisTab)
 *    - 8. 투자 실행 (InvestmentWorkspace)
 */

import React, { lazy, Suspense, useState, useEffect, useCallback, useRef } from 'react';
import { 
  BarChart3, Target, Scale, History, Settings, RefreshCw, ListChecks
} from 'lucide-react';
import { api } from './utils/api';
import { getAuthSession, clearAuthSession, onAuthExpired } from './utils/authSession';
import Header from './components/Header';
import AuthModal from './components/AuthModal';
import DashboardTab from './components/Tab1Dashboard/DashboardTab';
import ViewLoading from './components/common/ViewLoading';
import BrokerBalanceBanner from './components/common/BrokerBalanceBanner';
import DeferredDialog from './components/common/DeferredDialog';
import { useMarketRevalidation } from './utils/useMarketRevalidation';
import { usePortfolioPerformance } from './utils/usePortfolioPerformance';
import {useInvestmentExecution} from './utils/useInvestmentExecution';
import {
  readInitialViewMode,
  rememberViewMode,
  readInitialOverviewCrypto,
  rememberOverviewCrypto,
} from './utils/calmMetrics';

// Keep the initial dashboard eager; fetch other screens only when selected.
const AccountsTab = lazy(() => import('./components/Tab2Accounts/AccountsTab'));
const WeightsTab = lazy(() => import('./components/Tab2Weights/WeightsTab'));
const RebalanceTab = lazy(() => import('./components/Tab3Rebalance/RebalanceTab'));
const InvestmentWorkspace=lazy(()=>import('./components/Tab8Execution/InvestmentWorkspace'));
const HistoryTab = lazy(() => import('./components/Tab4History/HistoryTab'));
const CryptoTab = lazy(() => import('./components/Tab5Crypto/CryptoTab'));
const SettingsTab = lazy(() => import('./components/Tab5Settings/SettingsTab'));
const AnalysisTab = lazy(() => import('./components/Tab6Analysis/AnalysisTab'));
const ManagePortfoliosModal = lazy(() => import('./components/Portfolios/ManagePortfoliosModal'));
const AllPortfoliosOverview = lazy(() => import('./components/Portfolios/AllPortfoliosOverview'));

const TABS = [
  { id: 'tab1', label: '📊 1. 포트폴리오 현황', icon: BarChart3 },
  { id: 'accounts', label: '💳 2. 계좌 현황 및 한도', icon: BarChart3 },
  { id: 'tab2', label: '🎯 3. 목표 비중 설정', icon: Target },
  { id: 'tab3', label: '⚖️ 4. 리밸런싱 전략', icon: Scale },
  { id: 'tab4', label: '📝 5. 매매 및 입출금 기록', icon: History },
  { id: 'tab5', label: '⚙️ 6. 계좌 마스터 관리', icon: Settings },
  { id: 'tab6', label: '🔎 7. 분석 및 확인', icon: BarChart3 },
  { id: 'tab8', label: '🧭 8. 투자 실행', icon: ListChecks },
];

export default function App() {
  const [isAuthenticated, setIsAuthenticated] = useState(() => {
    return Boolean(getAuthSession());
  });

  const [theme, setTheme] = useState(() => {
    return localStorage.getItem('portfolio_theme') || 'dark';
  });

  const [activeTab, setActiveTab] = useState('tab1');
  const [analysisFocus,setAnalysisFocus]=useState(null);
  const openRealizedReport=()=>{setAnalysisFocus({section:'realized',key:crypto.randomUUID()});setActiveTab('tab6');};
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  // Global View Mode State ('calm' default ON | 'detailed')
  const [viewMode, setViewMode] = useState(() => readInitialViewMode());

  const handleViewModeChange = (mode) => {
    const next = rememberViewMode(mode);
    setViewMode(next);
  };

  // Currency Display Mode State ('KRW' | 'USD') - MTS Style
  const [currencyMode, setCurrencyMode] = useState(() => {
    return localStorage.getItem('portfolio_currency_mode') || 'KRW';
  });

  const handleCurrencyModeChange = (mode) => {
    setCurrencyMode(mode);
    localStorage.setItem('portfolio_currency_mode', mode);
  };

  // Portfolios State
  const [portfolios, setPortfolios] = useState([]);
  const [currentPortfolioId, setCurrentPortfolioId] = useState(() => {
    return localStorage.getItem('active_portfolio_id') || 'default';
  });
  const [executionInput,setExecutionInput]=useState(null);
  const [executionSelection,setExecutionSelection]=useState(null);
  const [historyMounted,setHistoryMounted]=useState(false);
  const [writers,setWriters]=useState({});
  const writing=Object.values(writers).some(Boolean);
  const historyBusy=useCallback(value=>setWriters(old=>({...old,history:value})),[]);
  const executionBusy=useCallback(value=>setWriters(old=>({...old,execution:value})),[]);
  const executionHistoryBusy=useCallback(value=>setWriters(old=>({...old,executionHistory:value})),[]);
  useEffect(()=>{if(activeTab==='tab4' || executionInput)setHistoryMounted(true);},[activeTab,executionInput]);
  const [isManagePortfoliosOpen, setIsManagePortfoliosOpen] = useState(false);

  // Global Data
  const [dashboardData, setDashboardData] = useState(() => {
    try {
      const pid = localStorage.getItem('active_portfolio_id') || 'default';
      const saved = sessionStorage.getItem('portfolio_dashboard_v2_' + pid);
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const [assets, setAssets] = useState([]);
  const [accounts, setAccounts] = useState([]);
  const [pricesData, setPricesData] = useState(null);
  const [usdKrw, setUsdKrw] = useState(1380.0);
  const [rateSource, setRateSource] = useState('');
  const [loadedBundle, setLoadedBundle] = useState(null);
  const performance = usePortfolioPerformance(
    currentPortfolioId, loadedBundle, isAuthenticated, performanceViewActive(activeTab, executionInput),
  );
  const updateMarketHeader = useCallback((snapshot) => {
    if (snapshot?.usd_krw) setUsdKrw(snapshot.usd_krw);
    if (snapshot?.rate_source) setRateSource(snapshot.rate_source);
  }, []);

  // Apply Theme & View Mode to document root
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('portfolio_theme', theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.setAttribute('data-view-mode', viewMode);
  }, [viewMode]);

  const handleSelectPortfolio = (pid) => {
    if(writing){alert('저장 중인 요청이 끝난 뒤 포트폴리오를 변경해주세요.');return;}
    setExecutionInput(null);setExecutionSelection(null);setHistoryMounted(false);
    setChildRefreshKey(0);
    setLoadedBundle(null);
    setCurrentPortfolioId(pid);
    localStorage.setItem('active_portfolio_id', pid);
    // 복원 가능한 세션 캐시가 있는 경우 즉시 반영
    try {
      const saved = sessionStorage.getItem('portfolio_dashboard_v2_' + pid);
      if (saved) setDashboardData(JSON.parse(saved));
    } catch {}
  };

  const currentPortfolioIdRef = useRef(currentPortfolioId);
  currentPortfolioIdRef.current = currentPortfolioId;

  const dashboardDataRef = useRef(dashboardData);
  dashboardDataRef.current = dashboardData;

  const [childRefreshKey, setChildRefreshKey] = useState(0);
  const [brokerChecks, setBrokerChecks] = useState(null);
  const [brokerChecksRunning, setBrokerChecksRunning] = useState(false);
  const [brokerChecksError, setBrokerChecksError] = useState('');
  const [externalCashReview, setExternalCashReview] = useState(null);
  const [externalHistoryAction, setExternalHistoryAction] = useState(null);
  const brokerCheckSeq = useRef(0);
  const refreshBrokerChecks = useCallback(async (pid) => {
    if (!pid || pid === 'all' || pid === 'crypto') {
      setBrokerChecks(null);
      return;
    }
    const seq = ++brokerCheckSeq.current;
    try {
      const res = await api.getBrokerBalanceChecks(pid);
      if (seq === brokerCheckSeq.current && pid === currentPortfolioIdRef.current) {
        setBrokerChecks(res);
        setBrokerChecksError('');
      }
    } catch {
      if (seq === brokerCheckSeq.current && pid === currentPortfolioIdRef.current) {
        setBrokerChecks(null);
      }
    }
  }, []);
  const handleRunBrokerCheck = async () => {
    const pid = currentPortfolioIdRef.current;
    if (!pid || pid === 'all' || pid === 'crypto' || brokerChecksRunning) return;
    setBrokerChecksRunning(true);
    setBrokerChecksError('');
    try {
      const res = await api.runBrokerBalanceChecks({ portfolio_id: pid });
      if (pid === currentPortfolioIdRef.current) setBrokerChecks(res);
    } catch (err) {
      if (pid === currentPortfolioIdRef.current) setBrokerChecksError(err.message || '나무 잔고 대조 실행에 실패했습니다.');
    } finally {
      setBrokerChecksRunning(false);
    }
  };
  const handleDismissBrokerCheck = async (checkId) => {
    try {
      await api.dismissBrokerBalanceCheck(checkId);
      await refreshBrokerChecks(currentPortfolioIdRef.current);
    } catch (err) {
      setBrokerChecksError(err.message || '알림 숨김 처리에 실패했습니다.');
    }
  };
  const handleOpenBrokerSettlement = (req) => {
    setExternalCashReview({ ...req, key: crypto.randomUUID() });
    setHistoryMounted(true);
    setActiveTab('tab4');
  };
  const handleOpenBrokerAction = (type, item) => {
    setExternalHistoryAction({ type, portfolioId: item.portfolio_id || currentPortfolioIdRef.current, accountId: item.account_id, key: crypto.randomUUID() });
    setHistoryMounted(true);
    setActiveTab('tab4');
  };
  const investment=useInvestmentExecution(currentPortfolioId,activeTab==='tab8',isAuthenticated,childRefreshKey);
  const closeExecutionInput=()=>setExecutionInput(null);
  const openInvestment=selection=>{setExecutionInput(null);setExecutionSelection(selection);setActiveTab('tab8');};
  const requestSequence = useRef(0);
  useEffect(() => onAuthExpired(() => {
    requestSequence.current++;
    brokerCheckSeq.current++;
    setIsAuthenticated(false);
    setDashboardData(null);
    setLoadedBundle(null);
    setBrokerChecks(null);
    setAssets([]);
    setAccounts([]);
    setPricesData(null);
  }), []);

  const loadAllData = useCallback(async (forceRefresh = false, targetPid = null) => {
    const pid = targetPid || currentPortfolioIdRef.current;
    const sequence = ++requestSequence.current;
    if (forceRefresh) {
      setRefreshing(true);
      setChildRefreshKey(k => k + 1);
    } else if (!dashboardDataRef.current) {
      setLoading(true);
    }
    setError('');

    try {
      // If viewing 'all' (전체 자산 종합 요약) or 'crypto', respective tabs handle their own data.
      // We only fetch portfolios list and lightweight exchange rate to keep header updated without blocking.
      if (pid === 'all' || pid === 'crypto') {
        const [portsRes, rateRes] = await Promise.all([
          api.getPortfolios(),
          api.getExchangeRate(),
        ]);
        if (sequence !== requestSequence.current || pid !== currentPortfolioIdRef.current) return;
        setPortfolios(portsRes.portfolios || []);
        if (rateRes) {
          setUsdKrw(rateRes.usd_krw || 1380.0);
          setRateSource(rateRes.rate_source || '');
        }
        return;
      }

      // If viewing a specific portfolio, fetch all portfolio-specific data in ONE single unified bundle request
      const bundle = await api.getPortfolioBundle(pid, forceRefresh);
      if (sequence !== requestSequence.current || pid !== currentPortfolioIdRef.current) return;

      setPortfolios(bundle.portfolios || []);
      setPricesData(bundle.prices_data);
      setDashboardData(bundle.dashboard);
      try {
        sessionStorage.setItem('portfolio_dashboard_v2_' + pid, JSON.stringify(bundle.dashboard));
      } catch {}
      setAssets(bundle.assets || []);
      setAccounts(bundle.accounts || []);
      setUsdKrw(bundle.usd_krw || 1380.0);
      setRateSource(bundle.rate_source || '');
      setLoadedBundle({ portfolioId: pid });
      return {ok:true};
    } catch (err) {
      if (sequence !== requestSequence.current || pid !== currentPortfolioIdRef.current) return;
      console.error('Failed to load portfolio data:', err);
      setError(err.message || '데이터를 불러오는 중 오류가 발생했습니다.');
      return {ok:false,error:err};
    } finally {
      if (sequence === requestSequence.current && pid === currentPortfolioIdRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  const reloadAfterSave = async () => {
    const result = await loadAllData(false,currentPortfolioIdRef.current);
    if (result?.error) throw result.error;
    refreshBrokerChecks(currentPortfolioIdRef.current);
  };

  useEffect(() => {
    if (isAuthenticated) {
      loadAllData(false, currentPortfolioId);
    }
  }, [isAuthenticated, currentPortfolioId, loadAllData]);

  useEffect(() => {
    setBrokerChecksError('');
    if (isAuthenticated && !['all', 'crypto'].includes(currentPortfolioId)) {
      refreshBrokerChecks(currentPortfolioId);
    } else {
      setBrokerChecks(null);
    }
  }, [isAuthenticated, currentPortfolioId, childRefreshKey, refreshBrokerChecks]);

  useMarketRevalidation(dashboardData?.market_status, () => loadAllData(false, currentPortfolioId),
    currentPortfolioId, isAuthenticated && !refreshing && !['all', 'crypto'].includes(currentPortfolioId));

  if (!isAuthenticated) {
    return <AuthModal onAuthenticated={() => setIsAuthenticated(true)} />;
  }

  const priceMap = pricesData?.price_map || {};

  return (
    <div className="app-container">
      {/* Header with Theme & Portfolio Selector & Currency Toggle */}
      <Header
        usdKrw={usdKrw}
        rateSource={rateSource}
        onRefresh={() => loadAllData(true, currentPortfolioId)}
        refreshing={refreshing}
        currentTheme={theme}
        onThemeChange={setTheme}
        portfolios={portfolios}
        currentPortfolioId={currentPortfolioId}
        onSelectPortfolio={handleSelectPortfolio}
        onOpenManagePortfolios={() => setIsManagePortfoliosOpen(true)}
        currencyMode={currencyMode}
        onCurrencyModeChange={handleCurrencyModeChange}
        viewMode={viewMode}
        onViewModeChange={handleViewModeChange}
        onLogout={() => clearAuthSession()}
      />

      {/* Error Alert */}
      {error && (
        <div className="alert-banner alert-danger" style={{ marginBottom: '20px' }}>
          <span>⚠️ {error}</span>
        </div>
      )}

      {/* Content View: When 'all' is selected -> AllPortfoliosOverview */}
      {currentPortfolioId === 'all' ? (
        <main>
          <Suspense fallback={<ViewLoading />}>
            <AllPortfoliosOverview
              key={childRefreshKey}
              onMarketUpdate={updateMarketHeader}
              forceRefreshOnMount={childRefreshKey > 0}
              currencyMode={currencyMode}
              viewMode={viewMode}
              defaultIncludeCrypto={readInitialOverviewCrypto()}
              onIncludeCryptoChange={rememberOverviewCrypto}
              onSelectPortfolio={(id) => {
                if (id === 'tab_crypto' || id === 'crypto') {
                  handleSelectPortfolio('crypto');
                } else {
                  handleSelectPortfolio(id);
                  setActiveTab('tab1');
                }
              }}
            />
          </Suspense>
        </main>
      ) : currentPortfolioId === 'crypto' ? (
        /* Content View: When 'crypto' is selected -> Independent Crypto Dashboard */
        <main>
          <Suspense fallback={<ViewLoading />}>
            <CryptoTab key={childRefreshKey} forceRefreshOnMount={childRefreshKey > 0} currentPortfolioId={currentPortfolioId} viewMode={viewMode} />
          </Suspense>
        </main>
      ) : (
        <>
          {/* Tabs Navigation for individual financial portfolio */}
          <label className="mobile-tab-selector">화면 선택<select className="input-select" aria-label="포트폴리오 화면 선택" value={activeTab} disabled={writing} onChange={e=>setActiveTab(e.target.value)}>{TABS.map(tab=><option value={tab.id} key={tab.id}>{tab.label}</option>)}</select></label>
          <nav className="tabs-nav desktop-tabs">
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  className={`tab-btn ${isActive ? 'active' : ''}`}
                  aria-current={isActive ? 'page' : undefined}
                  disabled={writing} onClick={() => setActiveTab(tab.id)}
                >
                  <Icon size={18} />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </nav>

          {/* Tab Contents */}
          {loading && !dashboardData ? (
            <div className="section-card" style={{ textAlign: 'center', padding: '60px 20px' }}>
              <RefreshCw size={32} className="animate-spin" style={{ margin: '0 auto 16px auto', color: 'var(--accent-primary)' }} />
              <p style={{ color: 'var(--text-secondary)' }}>포트폴리오 및 실시간 시세 데이터를 불러오는 중입니다...</p>
            </div>
          ) : (
            <main>
              {(activeTab === 'tab1' || activeTab === 'tab4') && (
                <BrokerBalanceBanner
                  data={brokerChecks}
                  running={brokerChecksRunning}
                  error={brokerChecksError}
                  showWhenMatched={activeTab === 'tab4'}
                  onRunCheck={handleRunBrokerCheck}
                  onDismiss={handleDismissBrokerCheck}
                  onSettle={handleOpenBrokerSettlement}
                  onReviewCma={(item) => handleOpenBrokerAction('cma', item)}
                  onReviewLedger={(item) => handleOpenBrokerAction('ledger', item)}
                />
              )}
              <Suspense fallback={<ViewLoading />}>
                {activeTab === 'tab1' && (
                  <DashboardTab
                    key={currentPortfolioId}
                    currentPortfolioId={currentPortfolioId}
                    dashboardData={dashboardData}
                    assets={assets}
                    accounts={accounts}
                    currencyMode={currencyMode}
                    viewMode={viewMode}
                    onOpenRealized={openRealizedReport}
                    onOpenRebalance={() => setActiveTab('tab3')}
                    onRefresh={() => loadAllData(true, currentPortfolioId)}
                  />
                )}

                {activeTab === 'accounts' && <AccountsTab key={currentPortfolioId} dashboardData={dashboardData} currencyMode={currencyMode} viewMode={viewMode}/>}

                {activeTab === 'tab2' && (
                  <WeightsTab
                    key={currentPortfolioId}
                    portfolioId={currentPortfolioId}
                    portfolioName={portfolios.find(p=>p.id===currentPortfolioId)?.name}
                    allocationPolicy={portfolios.find(p=>p.id===currentPortfolioId)?.allocation_policy}
                    assets={assets}
                    accounts={accounts}
                    onSaved={reloadAfterSave}
                  />
                )}

                {activeTab === 'tab3' && (
                  <RebalanceTab
                    groupMode={Boolean(portfolios.find(p=>p.id===currentPortfolioId)?.allocation_policy?.version)}
                    key={currentPortfolioId}
                    onRefresh={() => loadAllData(true, currentPortfolioId)}
                    currentPortfolioId={currentPortfolioId}
                    onStartInvestment={openInvestment}
                  />
                )}

                {activeTab==='tab8' && (loadedBundle?.portfolioId!==currentPortfolioId?<ViewLoading/>:<InvestmentWorkspace key={currentPortfolioId} portfolioId={currentPortfolioId}
                  model={investment} accounts={accounts} usdKrw={usdKrw} selection={executionSelection} inputContext={executionInput}
                  writing={writing} onBusyChange={executionBusy} onCloseInput={closeExecutionInput} onStartInvestment={openInvestment}
                  onOpenPlans={()=>setActiveTab('tab3')} onOpenHistory={()=>setActiveTab('tab4')}
                  onRecord={(cycle,step)=>setExecutionInput({portfolio_id:currentPortfolioId,cycle_id:cycle.id,revision:cycle.revision,name:cycle.name,step,steps:cycle.steps})}/>)
                }
                {(historyMounted || activeTab==='tab4') && <div hidden={activeTab!=='tab4'}>
                  <HistoryTab key={currentPortfolioId} assets={assets} accounts={accounts} priceMap={priceMap} usdKrw={usdKrw}
                    pricesData={pricesData} currentPortfolioId={currentPortfolioId} performance={performance}
                    onOpenAnalysis={()=>setActiveTab('tab6')} onSaved={reloadAfterSave} onBusyChange={historyBusy}
                    active={activeTab==='tab4'} refreshRevision={childRefreshKey}
                    externalCashReview={externalCashReview} externalHistoryAction={externalHistoryAction}
                    onExecutionChanged={investment.available===true?investment.refresh:undefined}/>
                </div>}
                {executionInput && <div hidden={activeTab!=='tab8'} className="execution-journal-input">
                  <HistoryTab key={currentPortfolioId+'/'+executionInput.cycle_id+'/'+executionInput.step.id}
                    assets={assets} accounts={accounts} priceMap={priceMap} usdKrw={usdKrw} pricesData={pricesData}
                    currentPortfolioId={currentPortfolioId} performance={performance} onSaved={reloadAfterSave}
                    onBusyChange={executionHistoryBusy} embedded active={activeTab==='tab8'}
                    inputScope={'execution/'+executionInput.cycle_id+'/'+executionInput.step.id}
                    executionContext={executionInput} onExecutionChanged={investment.refresh} onRecorded={closeExecutionInput}
                    onExitExecution={()=>{setExecutionInput(null);setActiveTab('tab4');}}/>
                </div>}

                {activeTab === 'tab5' && (
                  <SettingsTab
                    pricesData={pricesData}
                    accounts={accounts}
                    assets={assets}
                    currentPortfolioId={currentPortfolioId}
                    onSaved={reloadAfterSave}
                  />
                )}
                {activeTab === 'tab6' && (
                  <AnalysisTab
                    key={currentPortfolioId}
                    portfolioId={currentPortfolioId}
                    assets={assets}
                    dashboardData={dashboardData}
                    performance={performance}
                    focusRequest={analysisFocus}
                    viewMode={viewMode}
                    onOpenHistory={() => setActiveTab('tab4')}
                  />
                )}
              </Suspense>
            </main>
          )}
        </>
      )}

      {/* Manage Portfolios Modal */}
      <DeferredDialog isOpen={isManagePortfoliosOpen} onClose={() => setIsManagePortfoliosOpen(false)}>
        <ManagePortfoliosModal
          isOpen={isManagePortfoliosOpen}
          onClose={() => setIsManagePortfoliosOpen(false)}
          portfolios={portfolios}
          currentPortfolioId={currentPortfolioId}
          onSelectPortfolio={handleSelectPortfolio}
          onRefresh={() => loadAllData(false, currentPortfolioId)}
        />
      </DeferredDialog>
    </div>
  );
}
