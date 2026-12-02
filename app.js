// ==========================================
// 1. ÉTAT GLOBAL
// ==========================================
const UP_COLOR = '#0ecb81';
const DOWN_COLOR = '#f6465d';
const FEE_RATE = 0.001;
const CANDLE_MAX = 150;
const CURRENCIES = {
    EUR: { code: 'EUR', symbol: '€' },
    USD: { code: 'USD', symbol: '$' },
    USDT: { code: 'USDT', symbol: '₮' }
};

// Les noms et cours viennent du serveur ; seules les icônes sont locales.
let cryptos = [
    ['ETH', 'Ξ'], ['SOL', '◎'], ['ADA', '₳'], ['XRP', '✕'], ['DOT', '●'],
    ['AVAX', '▲'], ['LINK', '⬡'], ['MATIC', 'S'], ['NEAR', 'N'], ['RNDR', 'R']
].map(([id, icon]) => ({
    id, icon, name: id, price: 0, prevPrice: 0, change24h: 0, high24h: 0, low24h: 0, volume24h: 0
}));

let selectedPairId = 'ETH';
let currentTradeSide = 'BUY';
let chartStyle = 'candle';
let timeframe = '1m';
let activeDbTable = 'users';
let displayCurrency = 'EUR';

let vulns = { idor: false, xss: false, sqli: false, csrf: false };

let db;
let currentUser;
let tradingChart = null;
let tradingChartStyle = null;
let candles = [];
let candleSeconds = 60;
let candleLoadToken = 0;
let marketRecentTrades = [];
let serverClockOffset = 0;
let eventSource = null;
let liveState = 'connecting';
let reconnectTimer = null;
let fallbackTimer = null;
let marketPollInFlight = false;
let marketPollFailed = false;
let appInitialized = false;

try {
    const saved = window.localStorage.getItem('apex.currency');
    if (saved && CURRENCIES[saved]) displayCurrency = saved;
} catch (_error) { /* stockage indisponible : on garde EUR */ }

const uiActions = {
    switchTab: value => switchTab(value),
    showAuthForm: value => showAuthForm(value),
    togglePairDropdown: () => togglePairDropdown(),
    setTradeSide: value => setTradeSide(value),
    setOrderPercent: value => setOrderPercent(Number(value)),
    setTimeframe: value => setTimeframe(value),
    toggleChartType: value => toggleChartType(value),
    selectPair: value => selectPair(value),
    openMarketPair: value => {
        selectPair(value);
        switchTab('trading');
    },
    quickDeposit: value => quickDeposit(Number(value)),
    runIdorCheck: () => runIdorCheck(),
    switchDbTable: value => switchDbTable(value),
    exportDbJson: () => exportDbJson(),
    resetDbToDefault: () => resetDbToDefault(),
    toggleGlobalSecurityMode: () => toggleGlobalSecurityMode(),
    triggerCsrfSimulation: () => triggerCsrfSimulation(),
    clearAuditConsole: () => clearAuditConsole(),
    closeAuthModal: () => closeAuthModal(),
    openAuthModal: () => openAuthModal(),
    retryInitialization: () => initializeApp(),
    logout: () => logout(),
    handleTradeSubmission: (_value, _element, event) => handleTradeSubmission(event),
    handleLoginSubmit: (_value, _element, event) => handleLoginSubmit(event),
    handleRegisterSubmit: (_value, _element, event) => handleRegisterSubmit(event)
};

document.addEventListener('click', event => {
    const element = event.target.closest('[data-action]');
    if (element) uiActions[element.dataset.action]?.(element.dataset.value, element, event);
    if (!event.target.closest('#pair-dropdown') && !event.target.closest('[data-action="togglePairDropdown"]')) {
        document.getElementById('pair-dropdown')?.classList.add('hidden');
    }
});
document.addEventListener('submit', event => {
    const action = event.target.dataset.submitAction;
    if (action) {
        event.preventDefault();
        uiActions[action]?.(null, event.target, event);
    }
});
document.addEventListener('input', event => {
    const action = event.target.dataset.inputAction;
    if (action === 'calculateOrderSummary') {
        calculateOrderSummary();
        syncPercentRange();
    }
    if (action === 'orderPercentRange') setOrderPercent(Number(event.target.value) / 100, true);
    if (action === 'filterMarketList') filterMarketList();
});
document.addEventListener('keyup', event => {
    if (event.target.dataset.keyupAction === 'filterMarketTable') filterMarketTable();
});
document.addEventListener('change', event => {
    const action = event.target.dataset.changeAction;
    if (action === 'toggleIndividualVuln') toggleIndividualVuln(event.target.dataset.vuln, event.target.checked);
    if (action === 'setDisplayCurrency') setDisplayCurrency(event.target.value);
});

// ==========================================
// 2. FORMATAGE (devise d'affichage)
// ==========================================
function currencyRate() {
    return db?.fiat_rates?.[displayCurrency] ?? 1;
}

function toDisplay(eur) {
    return Number(eur || 0) * currencyRate();
}

function fmtNumber(value, digits = 2) {
    return new Intl.NumberFormat('fr-FR', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
    }).format(Number.isFinite(value) ? value : 0);
}

function priceDigits(displayValue) {
    const abs = Math.abs(displayValue);
    if (abs < 1) return 4;
    if (abs < 100) return 3;
    return 2;
}

function withSymbol(text) {
    if (displayCurrency === 'EUR') return `${text} €`;
    if (displayCurrency === 'USD') return `$${text}`;
    return `${text} USDT`;
}

function fmtMoney(eur, digits = 2) {
    return withSymbol(fmtNumber(toDisplay(eur), digits));
}

function fmtPrice(eur) {
    const value = toDisplay(eur);
    return withSymbol(fmtNumber(value, priceDigits(value)));
}

function fmtPct(value) {
    const number = Number(value) || 0;
    return `${number >= 0 ? '+' : ''}${fmtNumber(number, 2)}%`;
}

function fmtDate(value) {
    const parsed = new Date(String(value).replace(' ', 'T'));
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString('fr-FR');
}

function pairLabel(id) {
    return `${id}/${displayCurrency}`;
}

function flash(element, direction) {
    if (!element || !direction) return;
    element.classList.remove('flash-up', 'flash-down');
    void element.offsetWidth;
    element.classList.add(direction > 0 ? 'flash-up' : 'flash-down');
}

function setDepth(container) {
    container.querySelectorAll('[data-depth]').forEach(row => {
        row.style.setProperty('--depth', `${row.dataset.depth}%`);
    });
}

function isTabVisible(name) {
    const tab = document.getElementById(`tab-${name}`);
    return Boolean(tab) && !tab.classList.contains('hidden');
}

function selectedCrypto() {
    return cryptos.find(crypto => crypto.id === selectedPairId);
}

function ownWallet() {
    return db?.wallets?.find(wallet => wallet.user_id === currentUser?.id);
}

// ==========================================
// 3. INITIALISATION
// ==========================================
window.addEventListener('load', initializeApp);

async function initializeApp() {
    showPageLoader('Initialisation d’ApexPro', 'Connexion au moteur de données...');
    try {
        db = await apiRequest('/api/state');
        currentUser = db.current_user || db.users[0];
        initializeAuthenticatedApp();
        hidePageLoader();
    } catch (error) {
        if (error.status === 401) {
            hidePageLoader();
            openAuthModal();
        } else {
            showLoaderError(error);
        }
    }
}

function initializeAuthenticatedApp() {
    document.getElementById('currency-select').value = displayCurrency;
    refreshCurrencyLabels();
    renderHeaderUser();
    applyMarketSnapshot(db.market);
    selectPair(selectedPairId);
    renderUserOrdersHistory();
    renderWalletTab();
    renderDbInspector();
    connectStream();
    if (!fallbackTimer) fallbackTimer = setInterval(refreshSharedMarket, 3000);
    if (!appInitialized) logSiemEvent('EXCHANGE_READY', 'Moteur Spot ApexPro prêt.');
    appInitialized = true;
}

function refreshCurrencyLabels() {
    document.querySelectorAll('[data-cur-label]').forEach(element => {
        element.innerText = displayCurrency;
    });
}

function setDisplayCurrency(code) {
    if (!CURRENCIES[code]) return;
    displayCurrency = code;
    try { window.localStorage.setItem('apex.currency', code); } catch (_error) { /* ignoré */ }
    refreshCurrencyLabels();
    renderAll();
    showToast('Devise d’affichage', `Montants affichés en ${code} (taux simulés).`, 'info');
}

function renderAll() {
    const crypto = selectedCrypto();
    document.getElementById('header-pair-name').innerText = pairLabel(selectedPairId);
    document.getElementById('chart-title').innerText = pairLabel(selectedPairId);
    renderTicker();
    renderMarketList();
    renderPairDropdownItems();
    if (crypto) updateHeaderStats(crypto);
    renderOrderBook();
    renderLiveTradesStream();
    renderMarketsTable();
    renderWalletTab();
    renderUserOrdersHistory();
    updateHeaderPortfolioBalance();
    calculateOrderSummary();
    buildChart();
}

// ==========================================
// 4. FLUX TEMPS RÉEL (SSE) + REPLI
// ==========================================
function setLiveStatus(state) {
    liveState = state;
    const pill = document.getElementById('live-status');
    const label = document.getElementById('live-status-label');
    if (!pill || !label) return;
    pill.dataset.state = state;
    label.innerText = state === 'live' ? 'En direct' : state === 'offline' ? 'Hors ligne' : 'Connexion…';
}

function connectStream() {
    if (eventSource || typeof EventSource === 'undefined') return;
    clearTimeout(reconnectTimer);
    setLiveStatus('connecting');
    const stream = new EventSource('/api/stream');
    eventSource = stream;
    stream.onopen = () => setLiveStatus('live');
    stream.addEventListener('market', event => {
        setLiveStatus('live');
        try { applyMarketSnapshot(JSON.parse(event.data)); } catch (error) { console.error(error); }
    });
    stream.addEventListener('account', event => {
        try { applyAccount(JSON.parse(event.data)); } catch (error) { console.error(error); }
    });
    stream.addEventListener('admin', event => {
        try { applyAdminState(JSON.parse(event.data)); } catch (error) { console.error(error); }
    });
    stream.addEventListener('revoked', () => {
        closeStream();
        showToast('Session terminée', 'Reconnecte-toi pour continuer.', 'warning');
        window.setTimeout(() => window.location.reload(), 1200);
    });
    stream.onerror = () => {
        if (stream.readyState === EventSource.CLOSED) {
            closeStream();
            setLiveStatus('offline');
            scheduleReconnect();
        } else {
            setLiveStatus('connecting');
        }
    };
}

function closeStream() {
    if (eventSource) eventSource.close();
    eventSource = null;
}

function scheduleReconnect() {
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(async () => {
        try {
            await apiRequest('/api/market');
            connectStream();
        } catch (error) {
            if (error.status === 401) {
                openAuthModal();
            } else {
                scheduleReconnect();
            }
        }
    }, 3000);
}

async function refreshSharedMarket() {
    if (liveState === 'live' || marketPollInFlight || !currentUser) return;
    marketPollInFlight = true;
    try {
        const result = await apiRequest('/api/market');
        applyMarketSnapshot(result.market);
        marketPollFailed = false;
    } catch (error) {
        if (error.status === 401) {
            openAuthModal();
        } else if (!marketPollFailed) {
            showToast('Actualisation du marché impossible', error.message, 'error');
        }
        marketPollFailed = true;
    } finally {
        marketPollInFlight = false;
    }
}

function applyAccount(account) {
    if (!db || !currentUser) return;
    if (account.wallet) {
        const index = db.wallets.findIndex(wallet => wallet.user_id === currentUser.id);
        if (index >= 0) db.wallets[index] = account.wallet;
        else db.wallets.push(account.wallet);
    }
    db.transactions = db.transactions
        .filter(transaction => transaction.user_id !== currentUser.id)
        .concat(account.transactions)
        .sort((a, b) => b.id - a.id);
    updateHeaderPortfolioBalance();
    calculateOrderSummary();
    renderMiniOrders();
    if (isTabVisible('wallet')) renderWalletTab();
    if (isTabVisible('history')) renderUserOrdersHistory();
}

function applyAdminState(state) {
    if (!db) return;
    db.users = state.users;
    db.wallets = state.wallets;
    db.transactions = state.transactions;
    db.audit_logs = state.audit_logs;
    if (isTabVisible('database')) renderDbInspector();
}

// ==========================================
// 5. MARCHÉ PARTAGÉ
// ==========================================
function applyMarketSnapshot(snapshot) {
    if (!snapshot || !Array.isArray(snapshot.assets) || !Array.isArray(snapshot.recent_trades)) {
        throw new Error('Données du marché partagées invalides.');
    }
    if (db) db.market = snapshot;
    if (snapshot.server_time) serverClockOffset = snapshot.server_time - Date.now();

    const assetsBySymbol = new Map(snapshot.assets.map(asset => [asset.symbol, asset]));
    const priceDirections = new Map();
    cryptos = cryptos.map(crypto => {
        const asset = assetsBySymbol.get(crypto.id);
        const price = Number(asset?.price);
        if (!asset || !Number.isFinite(price) || price <= 0) {
            throw new Error(`Cours partagé incomplet pour ${crypto.id}.`);
        }
        priceDirections.set(crypto.id, crypto.price ? Math.sign(price - crypto.price) : 0);
        return {
            ...crypto,
            name: String(asset.name),
            prevPrice: crypto.price || price,
            price,
            change24h: Number(asset.change24h),
            high24h: Number(asset.high24h),
            low24h: Number(asset.low24h),
            volume24h: Number(asset.volume24h)
        };
    });
    marketRecentTrades = snapshot.recent_trades;

    const active = selectedCrypto();
    if (active) {
        updateHeaderStats(active, priceDirections.get(active.id));
        updateLiveCandle(active);
    }
    renderTicker(priceDirections);
    renderMarketList(priceDirections);
    if (!document.getElementById('pair-dropdown').classList.contains('hidden')) renderPairDropdownItems();
    renderLiveTradesStream();
    renderOrderBook();
    if (isTabVisible('markets')) renderMarketsTable();
    if (db && currentUser) {
        updateHeaderPortfolioBalance();
        if (isTabVisible('wallet')) renderWalletTab();
    }
    if (document.getElementById('order-amount-input')) calculateOrderSummary();
}

function renderTicker(directions = new Map()) {
    const strip = document.getElementById('ticker-strip');
    if (!strip.querySelector('.ticker-track')) {
        const chips = cryptos.map(crypto => `
            <button type="button" class="ticker-chip" data-action="selectPair" data-value="${crypto.id}" data-id="${crypto.id}" tabindex="-1">
                <span class="ticker-sym">${escapeHtml(crypto.id)}</span>
                <span class="ticker-price font-mono-pro"></span>
                <span class="ticker-change font-mono-pro"></span>
            </button>`).join('');
        // Deux groupes identiques : l'animation CSS défile de -50 % puis reboucle sans à-coup.
        const group = `<div class="ticker-group">${chips}${chips}</div>`;
        strip.innerHTML = `<div class="ticker-track">${group}${group.replace('class="ticker-group"', 'class="ticker-group" aria-hidden="true"')}</div>`;
    }
    cryptos.forEach(crypto => {
        strip.querySelectorAll(`[data-id="${crypto.id}"]`).forEach(chip => {
            const priceEl = chip.querySelector('.ticker-price');
            const changeEl = chip.querySelector('.ticker-change');
            priceEl.innerText = fmtPrice(crypto.price);
            changeEl.innerText = fmtPct(crypto.change24h);
            changeEl.className = `ticker-change font-mono-pro ${crypto.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}`;
            chip.classList.toggle('is-active', crypto.id === selectedPairId);
            flash(priceEl, directions.get(crypto.id));
        });
    });
}

function renderMarketList(directions = new Map()) {
    const list = document.getElementById('market-list');
    if (list.children.length !== cryptos.length) {
        list.innerHTML = cryptos.map(crypto => `
            <button type="button" class="market-row" data-action="selectPair" data-value="${crypto.id}" data-id="${crypto.id}" data-search="${escapeHtml(`${crypto.id} ${crypto.name}`.toLowerCase())}">
                <span class="font-bold text-white"><span class="text-amber-400 mr-1">${escapeHtml(crypto.icon)}</span><span class="ml-name"></span></span>
                <span class="ml-price font-mono-pro text-gray-200"></span>
                <span class="ml-change font-mono-pro"></span>
            </button>`).join('');
    }
    cryptos.forEach(crypto => {
        const row = list.querySelector(`[data-id="${crypto.id}"]`);
        if (!row) return;
        row.dataset.search = `${crypto.id} ${crypto.name}`.toLowerCase();
        row.querySelector('.ml-name').innerText = pairLabel(crypto.id);
        const priceEl = row.querySelector('.ml-price');
        priceEl.innerText = fmtPrice(crypto.price);
        const changeEl = row.querySelector('.ml-change');
        changeEl.innerText = fmtPct(crypto.change24h);
        changeEl.className = `ml-change font-mono-pro ${crypto.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}`;
        row.classList.toggle('is-active', crypto.id === selectedPairId);
        flash(priceEl, directions.get(crypto.id));
    });
    filterMarketList();
}

function filterMarketList() {
    const query = (document.getElementById('market-list-search')?.value || '').trim().toLowerCase();
    document.querySelectorAll('#market-list .market-row').forEach(row => {
        row.classList.toggle('hidden', Boolean(query) && !row.dataset.search.includes(query));
    });
}

function renderPairDropdownItems() {
    const container = document.getElementById('pair-list-items');
    container.innerHTML = cryptos.map(crypto => `
        <div data-action="selectPair" data-value="${crypto.id}" class="flex items-center justify-between p-2 rounded hover:bg-[#2b2f36] cursor-pointer text-xs">
            <div class="flex items-center space-x-2">
                <span class="font-bold text-amber-400 font-mono">${escapeHtml(crypto.icon)}</span>
                <span class="font-bold text-white font-mono">${escapeHtml(pairLabel(crypto.id))}</span>
            </div>
            <div class="text-right font-mono">
                <div class="text-white font-bold">${escapeHtml(fmtPrice(crypto.price))}</div>
                <div class="text-[10px] ${crypto.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}">${fmtPct(crypto.change24h)}</div>
            </div>
        </div>
    `).join('');
}

function togglePairDropdown() {
    const dropdown = document.getElementById('pair-dropdown');
    dropdown.classList.toggle('hidden');
    if (!dropdown.classList.contains('hidden')) renderPairDropdownItems();
}

function selectPair(id) {
    const crypto = cryptos.find(item => item.id === id);
    if (!crypto) return;
    const changed = selectedPairId !== id;
    selectedPairId = id;

    document.getElementById('header-pair-icon').innerText = crypto.icon;
    document.getElementById('header-pair-name').innerText = pairLabel(id);
    document.getElementById('chart-title').innerText = pairLabel(id);
    document.getElementById('trade-symbol-label').innerText = id;
    document.getElementById('btn-order-label').innerText = `${currentTradeSide === 'BUY' ? 'Acheter' : 'Vendre'} ${id}`;
    document.getElementById('pair-dropdown').classList.add('hidden');

    updateHeaderStats(crypto);
    renderTicker();
    renderMarketList();
    renderLiveTradesStream();
    renderOrderBook();
    calculateOrderSummary();
    if (changed) {
        document.getElementById('order-amount-input').value = '';
        syncPercentRange();
    }
    loadCandles();
}

function updateHeaderStats(crypto, direction = 0) {
    const priceEl = document.getElementById('stat-price');
    priceEl.innerText = fmtPrice(crypto.price);
    priceEl.className = `text-xl font-bold ${crypto.price >= crypto.prevPrice ? 'text-pro-green' : 'text-pro-red'}`;
    flash(priceEl, direction);
    const eurHint = document.getElementById('stat-price-eur');
    eurHint.innerText = displayCurrency === 'EUR' ? '' : `≈ ${fmtNumber(crypto.price, priceDigits(crypto.price))} €`;
    const changeEl = document.getElementById('stat-change');
    changeEl.innerText = fmtPct(crypto.change24h);
    changeEl.className = `font-bold ${crypto.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}`;
    document.getElementById('stat-high').innerText = fmtPrice(crypto.high24h);
    document.getElementById('stat-low').innerText = fmtPrice(crypto.low24h);
    document.getElementById('stat-volume').innerText = fmtNumber(toDisplay(crypto.volume24h), 2);
}

// ==========================================
// 6. GRAPHIQUE (bougies réelles + ligne)
// ==========================================
async function loadCandles() {
    const token = ++candleLoadToken;
    try {
        const data = await apiRequest(`/api/market/candles?symbol=${encodeURIComponent(selectedPairId)}&tf=${encodeURIComponent(timeframe)}`);
        if (token !== candleLoadToken) return;
        candleSeconds = data.seconds;
        candles = data.candles.map(candle => ({
            t: candle.t, o: Number(candle.o), h: Number(candle.h), l: Number(candle.l), c: Number(candle.c)
        }));
        const crypto = selectedCrypto();
        if (crypto) updateLiveCandle(crypto, false);
        buildChart();
    } catch (error) {
        if (token === candleLoadToken && error.status !== 401) {
            showToast('Graphique', error.message, 'error');
        }
    }
}

function updateLiveCandle(crypto, refresh = true) {
    if (crypto.id !== selectedPairId || !candleSeconds) return;
    const now = Date.now() + serverClockOffset;
    const bucket = Math.floor(now / 1000 / candleSeconds) * candleSeconds * 1000;
    const last = candles[candles.length - 1];
    if (last && last.t === bucket) {
        last.c = crypto.price;
        last.h = Math.max(last.h, crypto.price);
        last.l = Math.min(last.l, crypto.price);
    } else if (!last || bucket > last.t) {
        const open = last ? last.c : crypto.price;
        candles.push({ t: bucket, o: open, h: Math.max(open, crypto.price), l: Math.min(open, crypto.price), c: crypto.price });
        if (candles.length > CANDLE_MAX) candles.shift();
    }
    if (refresh) refreshChartData();
}

function updateChartInfo() {
    const info = document.getElementById('chart-ohlc');
    const last = candles[candles.length - 1];
    if (!info) return;
    if (!last) {
        info.innerText = '';
        return;
    }
    const digits = priceDigits(last.c * currencyRate());
    const f = value => fmtNumber(value * currencyRate(), digits);
    const change = last.c - last.o;
    const pct = last.o ? change / last.o * 100 : 0;
    const colorClass = change >= 0 ? 'text-pro-green' : 'text-pro-red';
    info.className = `font-mono-pro text-[11px] ${colorClass}`;
    info.innerText = `O ${f(last.o)}  H ${f(last.h)}  B ${f(last.l)}  C ${f(last.c)}  ${change >= 0 ? '+' : '−'}${fmtNumber(Math.abs(change) * currencyRate(), digits)} (${fmtPct(pct)})`;
}

// Ligne pointillée et étiquette du dernier prix, comme sur Binance / TradingView.
const lastPricePlugin = {
    id: 'lastPrice',
    afterDatasetsDraw(chart) {
        const last = candles[candles.length - 1];
        const yScale = chart.scales.y;
        if (!last || !yScale) return;
        const rate = currencyRate();
        const y = yScale.getPixelForValue(last.c * rate);
        const { ctx, chartArea } = chart;
        if (y < chartArea.top || y > chartArea.bottom) return;
        const color = last.c >= last.o ? UP_COLOR : DOWN_COLOR;
        const text = fmtNumber(last.c * rate, priceDigits(last.c * rate));
        ctx.save();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.moveTo(chartArea.left, y);
        ctx.lineTo(chartArea.right, y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.font = '11px ui-monospace, SFMono-Regular, monospace';
        const width = ctx.measureText(text).width + 12;
        ctx.fillStyle = color;
        ctx.fillRect(chartArea.right, y - 9, width, 18);
        ctx.fillStyle = '#0b0e11';
        ctx.textBaseline = 'middle';
        ctx.fillText(text, chartArea.right + 6, y);
        ctx.restore();
    }
};

function candleLabel(timestamp) {
    const date = new Date(timestamp);
    const time = date.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    return timeframe === '1h'
        ? `${date.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' })} ${time}`
        : time;
}

function chartDatasets() {
    const rate = currencyRate();
    if (chartStyle === 'line') {
        const closes = candles.map(candle => candle.c * rate);
        const rising = closes.length < 2 || closes[closes.length - 1] >= closes[0];
        return [{
            label: 'Prix',
            data: closes,
            borderColor: rising ? UP_COLOR : DOWN_COLOR,
            backgroundColor: rising ? 'rgba(14, 203, 129, 0.10)' : 'rgba(246, 70, 93, 0.10)',
            fill: true,
            tension: 0.2,
            pointRadius: 0,
            pointHoverRadius: 4,
            borderWidth: 2
        }];
    }
    const colors = candles.map(candle => (candle.c >= candle.o ? UP_COLOR : DOWN_COLOR));
    return [
        {
            label: 'Mèche',
            data: candles.map(candle => [candle.l * rate, candle.h * rate]),
            backgroundColor: colors,
            borderWidth: 0,
            barThickness: 1,
            grouped: false,
            order: 2
        },
        {
            label: 'Corps',
            data: candles.map(candle => {
                const epsilon = candle.c * 0.00002;
                const low = Math.min(candle.o, candle.c);
                const high = Math.max(candle.o, candle.c);
                return [(high - low < epsilon ? low - epsilon : low) * rate, (high - low < epsilon ? high + epsilon : high) * rate];
            }),
            backgroundColor: colors,
            borderWidth: 0,
            barPercentage: 0.7,
            categoryPercentage: 1,
            grouped: false,
            order: 1
        }
    ];
}

function buildChart() {
    const canvas = document.getElementById('mainTradingChart');
    const empty = document.getElementById('chart-empty');
    if (typeof Chart === 'undefined') {
        empty.innerText = 'Graphique indisponible : Chart.js n’a pas pu être chargé.';
        empty.classList.remove('hidden');
        return;
    }
    if (tradingChart) {
        tradingChart.destroy();
        tradingChart = null;
    }
    empty.classList.toggle('hidden', candles.length > 0);
    const rate = currencyRate();
    tradingChartStyle = chartStyle;
    updateChartInfo();
    tradingChart = new Chart(canvas.getContext('2d'), {
        type: chartStyle === 'line' ? 'line' : 'bar',
        plugins: [lastPricePlugin],
        data: { labels: candles.map(candle => candleLabel(candle.t)), datasets: chartDatasets() },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            layout: { padding: { right: 4 } },
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { display: false },
                tooltip: {
                    filter: item => item.datasetIndex === (chartStyle === 'line' ? 0 : 1),
                    callbacks: {
                        label(context) {
                            const candle = candles[context.dataIndex];
                            if (!candle) return '';
                            const digits = priceDigits(candle.c * rate);
                            const f = value => fmtNumber(value * rate, digits);
                            return [`O ${f(candle.o)}  H ${f(candle.h)}`, `B ${f(candle.l)}  C ${f(candle.c)}`];
                        }
                    }
                }
            },
            scales: {
                x: {
                    grid: { color: '#1b1f26' },
                    ticks: { color: '#848e9c', maxTicksLimit: window.innerWidth < 640 ? 4 : 9, maxRotation: 0 }
                },
                y: {
                    position: 'right',
                    beginAtZero: false,
                    grace: '6%',
                    grid: { color: '#1b1f26' },
                    ticks: {
                        color: '#848e9c',
                        maxTicksLimit: 7,
                        callback: value => fmtNumber(Number(value), priceDigits(Number(value)))
                    }
                }
            }
        }
    });
}

function refreshChartData() {
    if (!tradingChart) return;
    updateChartEmptyState();
    updateChartInfo();
    tradingChart.data.labels = candles.map(candle => candleLabel(candle.t));
    tradingChart.data.datasets = chartDatasets();
    tradingChart.update('none');
}

function updateChartEmptyState() {
    document.getElementById('chart-empty').classList.toggle('hidden', candles.length > 0);
}

function toggleChartType(style) {
    chartStyle = style === 'line' ? 'line' : 'candle';
    const active = 'px-2.5 py-1 rounded bg-[#2b2f36] text-amber-400 text-xs font-bold';
    const inactive = 'px-2.5 py-1 rounded bg-[#0b0e11] text-gray-400 hover:text-white text-xs';
    document.getElementById('btn-chart-candle').className = chartStyle === 'candle' ? active : inactive;
    document.getElementById('btn-chart-line').className = chartStyle === 'line' ? active : inactive;
    buildChart();
}

function setTimeframe(tf) {
    timeframe = tf;
    document.querySelectorAll('.tf-btn').forEach(button => {
        const isActive = button.dataset.value === tf;
        button.className = `tf-btn text-[11px] px-2 py-1 rounded ${isActive ? 'bg-amber-500 text-black font-bold' : 'text-gray-400 hover:text-white'}`;
    });
    candles = [];
    buildChart();
    loadCandles();
}

// ==========================================
// 7. CARNET D'ORDRES (profondeur simulée) & TRANSACTIONS RÉELLES
// ==========================================
function pseudoRandom(seed) {
    const x = Math.sin(seed) * 10000;
    return x - Math.floor(x);
}

function orderBookSide(crypto, direction) {
    const levels = [];
    let cumulative = 0;
    for (let level = 1; level <= 8; level += 1) {
        const price = crypto.price * (1 + direction * (0.0002 + level * 0.0004));
        const seed = level * 12.9898 + direction * 78.233 + Math.floor(crypto.price * 100) * 0.013;
        const notional = 1500 + pseudoRandom(seed) * 9000; // en EUR
        const quantity = notional / price;
        cumulative += notional;
        levels.push({ price, quantity, notional, cumulative });
    }
    return levels;
}

function renderOrderBook() {
    const crypto = selectedCrypto();
    if (!crypto || !crypto.price) return;
    const asks = orderBookSide(crypto, 1);
    const bids = orderBookSide(crypto, -1);
    const maxDepth = Math.max(asks[asks.length - 1].cumulative, bids[bids.length - 1].cumulative);
    const row = (level, kind) => `
        <div class="ob-row ob-${kind}" data-depth="${(level.cumulative / maxDepth * 100).toFixed(1)}">
            <span class="text-left font-bold">${escapeHtml(fmtNumber(toDisplay(level.price), priceDigits(toDisplay(level.price))))}</span>
            <span>${escapeHtml(fmtNumber(level.quantity, level.quantity < 10 ? 4 : 2))}</span>
            <span>${escapeHtml(fmtNumber(toDisplay(level.notional), 0))}</span>
        </div>`;
    const asksContainer = document.getElementById('orderbook-asks-container');
    const bidsContainer = document.getElementById('orderbook-bids-container');
    asksContainer.innerHTML = asks.slice().reverse().map(level => row(level, 'ask')).join('');
    bidsContainer.innerHTML = bids.map(level => row(level, 'bid')).join('');
    setDepth(asksContainer);
    setDepth(bidsContainer);

    const mid = document.getElementById('orderbook-mid-value');
    mid.innerText = fmtPrice(crypto.price);
    mid.className = crypto.price >= crypto.prevPrice ? 'text-pro-green' : 'text-pro-red';
    const spread = (asks[0].price - bids[0].price) / crypto.price * 100;
    document.getElementById('orderbook-spread').innerText = `Spread ${fmtNumber(spread, 2)} %`;
}

function renderLiveTradesStream() {
    const container = document.getElementById('live-market-trades');
    const pair = `${selectedPairId}/EUR`;
    const trades = marketRecentTrades.filter(trade => trade.pair === pair).slice(0, 14);
    if (trades.length === 0) {
        container.innerHTML = '<div class="text-[11px] text-gray-500 text-center py-3">Aucune transaction récente sur cette paire</div>';
        return;
    }
    container.innerHTML = trades.map(trade => `
        <div class="grid grid-cols-3 text-[11px] text-right ${trade.side === 'BUY' ? 'text-pro-green' : 'text-pro-red'}">
            <span class="text-left">${escapeHtml(fmtNumber(toDisplay(trade.price), priceDigits(toDisplay(trade.price))))}</span>
            <span>${escapeHtml(fmtNumber(Number(trade.amount), 4))}</span>
            <span class="text-gray-500">${escapeHtml(trade.timestamp)}</span>
        </div>
    `).join('');
}

// ==========================================
// 8. NAVIGATION
// ==========================================
function switchTab(tabId) {
    const targetTab = document.getElementById(`tab-${tabId}`);
    if (!targetTab) return;
    if (['database', 'cyber-lab'].includes(tabId) && currentUser?.role !== 'SUPERADMIN') {
        showToast('Accès refusé', 'Cette page est réservée à l’administration.', 'error');
        return;
    }

    document.querySelectorAll('.tab-content').forEach(el => el.classList.add('hidden'));
    targetTab.classList.remove('hidden');
    document.querySelectorAll('.nav-btn').forEach(button => {
        const isActive = button.dataset.value === tabId && tabId !== 'cyber-lab';
        button.classList.toggle('text-amber-400', isActive);
        button.classList.toggle('bg-[#2b2f36]', isActive);
        button.classList.toggle('text-gray-400', !isActive);
        button.dataset.active = String(isActive);
    });

    if (tabId === 'trading') {
        if (tradingChart) tradingChart.resize();
    } else if (tabId === 'markets') {
        renderMarketsTable();
    } else if (tabId === 'wallet') {
        renderWalletTab();
    } else if (tabId === 'history') {
        renderUserOrdersHistory();
    } else if (tabId === 'database') {
        renderDbInspector();
    }
}

function renderHeaderUser() {
    const container = document.getElementById('header-user-section');
    const isAdmin = currentUser.role === 'SUPERADMIN';
    document.querySelectorAll('[data-admin-nav]').forEach(button => {
        button.classList.toggle('hidden', !isAdmin);
    });
    container.innerHTML = `
        <div class="text-right text-xs hidden sm:block">
            <div class="font-bold text-white">${escapeHtml(currentUser.username)}</div>
            <div class="text-[10px] text-purple-400 font-mono">${escapeHtml(currentUser.role)}</div>
        </div>
        <button data-action="logout" class="px-2.5 py-1 bg-[#2b2f36] hover:bg-gray-700 text-gray-200 rounded text-xs font-bold">
            <i class="fa-solid fa-right-from-bracket mr-1"></i>Déconnexion
        </button>
    `;
    updateHeaderPortfolioBalance();
}

function walletTotalEur(wallet) {
    let total = wallet.balance_eur;
    cryptos.forEach(crypto => {
        total += (wallet[crypto.id.toLowerCase()] || 0) * crypto.price;
    });
    return total;
}

function updateHeaderPortfolioBalance() {
    const wallet = ownWallet();
    if (!wallet) return;
    document.getElementById('header-portfolio-balance').innerText = fmtMoney(walletTotalEur(wallet));
}

// ==========================================
// 9. ORDRES
// ==========================================
function setTradeSide(side) {
    currentTradeSide = side;
    const buyBtn = document.getElementById('tab-buy-btn');
    const sellBtn = document.getElementById('tab-sell-btn');
    const submitBtn = document.getElementById('btn-submit-order');
    const label = document.getElementById('btn-order-label');
    const indicator = document.getElementById('trade-side-indicator');

    if (side === 'BUY') {
        buyBtn.className = 'py-2 rounded font-extrabold text-xs bg-pro-green text-black transition';
        sellBtn.className = 'py-2 rounded font-extrabold text-xs bg-[#2b2f36] text-gray-400 hover:text-white transition';
        submitBtn.className = 'w-full py-3 rounded font-extrabold text-sm bg-pro-green text-black hover:opacity-90 transition flex items-center justify-center space-x-2';
        label.innerText = `Acheter ${selectedPairId}`;
        indicator.innerText = 'Achat Spot';
    } else {
        sellBtn.className = 'py-2 rounded font-extrabold text-xs bg-pro-red text-white transition';
        buyBtn.className = 'py-2 rounded font-extrabold text-xs bg-[#2b2f36] text-gray-400 hover:text-white transition';
        submitBtn.className = 'w-full py-3 rounded font-extrabold text-sm bg-pro-red text-white hover:opacity-90 transition flex items-center justify-center space-x-2';
        label.innerText = `Vendre ${selectedPairId}`;
        indicator.innerText = 'Vente Spot';
    }
    document.getElementById('order-amount-input').value = '';
    syncPercentRange();
    calculateOrderSummary();
}

function maxOrderQuantity() {
    const wallet = ownWallet();
    const crypto = selectedCrypto();
    if (!wallet || !crypto) return 0;
    if (currentTradeSide === 'BUY') return wallet.balance_eur / (1 + FEE_RATE) / crypto.price;
    return wallet[selectedPairId.toLowerCase()] || 0;
}

function setOrderPercent(pct, fromRange = false) {
    const quantity = Math.floor(maxOrderQuantity() * pct * 1e6) / 1e6;
    document.getElementById('order-amount-input').value = quantity > 0 ? String(quantity) : '';
    if (!fromRange) syncPercentRange();
    calculateOrderSummary();
}

function syncPercentRange() {
    const range = document.getElementById('order-percent-range');
    const amount = parseFloat(document.getElementById('order-amount-input').value) || 0;
    const max = maxOrderQuantity();
    range.value = max > 0 ? String(Math.min(100, Math.round(amount / max * 100))) : '0';
}

function feeDigits(feeEur) {
    const value = Math.abs(toDisplay(feeEur));
    if (value === 0 || value >= 1) return 2;
    return value >= 0.01 ? 3 : 6;
}

function calculateOrderSummary() {
    const crypto = selectedCrypto();
    const wallet = ownWallet();
    if (!crypto || !wallet) return;
    const amount = parseFloat(document.getElementById('order-amount-input').value) || 0;
    const total = amount * crypto.price;
    const fee = total * FEE_RATE;

    document.getElementById('summary-price').innerText = fmtPrice(crypto.price);
    document.getElementById('summary-fee').innerText = fmtMoney(fee, feeDigits(fee));
    document.getElementById('summary-total-label').innerText = currentTradeSide === 'BUY' ? 'Total à payer' : 'Total à recevoir';
    document.getElementById('summary-total').innerText = fmtMoney(currentTradeSide === 'BUY' ? total + fee : total - fee);

    document.getElementById('trade-avail-bal').innerText = currentTradeSide === 'BUY'
        ? fmtMoney(wallet.balance_eur)
        : `${fmtNumber(wallet[selectedPairId.toLowerCase()] || 0, 4)} ${selectedPairId}`;
}

async function handleTradeSubmission(e) {
    e.preventDefault();
    const amount = parseFloat(document.getElementById('order-amount-input').value);
    const noteVal = document.getElementById('order-note-input').value;
    const crypto = selectedCrypto();

    if (!ownWallet() || !crypto || Number.isNaN(amount) || amount <= 0) {
        showToast('Erreur ordre', 'Saisissez une quantité valide.', 'error');
        return;
    }
    if (vulns.xss) {
        logSiemEvent('XSS_SIMULATION_BLOCKED', 'Note échappée à l’affichage, jamais interprétée comme HTML.');
    }

    try {
        db = await apiRequest('/api/trade', {
            method: 'POST',
            body: JSON.stringify({
                pair: `${crypto.id}/EUR`,
                side: currentTradeSide,
                amount,
                note: noteVal
            })
        });
        applyMarketSnapshot(db.market);
        renderUserOrdersHistory();
        renderWalletTab();
        updateHeaderPortfolioBalance();
        document.getElementById('order-amount-input').value = '';
        document.getElementById('order-note-input').value = '';
        syncPercentRange();
        calculateOrderSummary();
        showToast('Ordre exécuté', `${currentTradeSide === 'BUY' ? 'Achat' : 'Vente'} de ${amount} ${crypto.id} réussi.`, 'success');
    } catch (error) {
        showToast('Ordre refusé', error.message, 'error');
    }
}

function orderRowHtml(t) {
    return `
        <div class="bg-[#0b0e11] p-2 rounded border border-[#2b2f36] text-[11px] flex justify-between items-center">
            <div>
                <div class="flex items-center space-x-2">
                    <span class="font-bold ${t.side === 'BUY' ? 'text-pro-green' : 'text-pro-red'}">${escapeHtml(t.side)}</span>
                    <span class="text-white">${escapeHtml(String(t.pair).replace('/EUR', `/${displayCurrency}`))}</span>
                </div>
                <div class="text-[10px] text-gray-500">${escapeHtml(fmtDate(t.timestamp))}</div>
                <div class="text-[10px] text-purple-300 italic">${escapeHtml(t.note)}</div>
            </div>
            <div class="text-right">
                <div class="text-gray-200 font-bold">${escapeHtml(fmtNumber(Number(t.amount), 4))} @ ${escapeHtml(fmtPrice(t.price))}</div>
                <div class="text-[10px] text-gray-400">${escapeHtml(fmtMoney(t.total))} · frais ${escapeHtml(fmtMoney(t.fee || 0, feeDigits(t.fee || 0)))}</div>
            </div>
        </div>`;
}

function renderMiniOrders() {
    const container = document.getElementById('mini-orders');
    const mine = db.transactions.filter(t => t.user_id === currentUser.id).slice(0, 5);
    document.getElementById('mini-orders-count').innerText = `${mine.length} ordre${mine.length > 1 ? 's' : ''}`;
    container.innerHTML = mine.length
        ? mine.map(orderRowHtml).join('')
        : '<div class="text-[11px] text-gray-500 text-center py-3">Aucun ordre récent</div>';
}

function renderUserOrdersHistory() {
    const container = document.getElementById('user-order-history');
    const userTxs = db.transactions.filter(t => t.user_id === currentUser.id);
    document.getElementById('user-tx-count').innerText = `${userTxs.length} ordre${userTxs.length > 1 ? 's' : ''}`;
    container.innerHTML = userTxs.length
        ? userTxs.map(orderRowHtml).join('')
        : '<div class="text-[11px] text-gray-500 text-center py-3">Aucun ordre récent</div>';
    renderMiniOrders();
}

// ==========================================
// 10. MARCHÉS
// ==========================================
function renderMarketsTable() {
    const tbody = document.getElementById('markets-table-body');
    tbody.innerHTML = cryptos.map(c => `
        <tr class="hover:bg-[#2b2f36]/40 cursor-pointer" data-action="openMarketPair" data-value="${c.id}">
            <td data-label="Paire / crypto" class="p-3 font-bold text-white flex items-center space-x-2">
                <span class="text-amber-400 font-mono text-sm">${escapeHtml(c.icon)}</span>
                <span>${escapeHtml(c.name)} (${escapeHtml(pairLabel(c.id))})</span>
            </td>
            <td data-label="Cours" class="p-3 text-white font-bold">${escapeHtml(fmtPrice(c.price))}</td>
            <td data-label="Variation 24h" class="p-3 font-bold ${c.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}">${fmtPct(c.change24h)}</td>
            <td data-label="Plus haut 24h" class="market-mobile-extra p-3 text-gray-300">${escapeHtml(fmtPrice(c.high24h))}</td>
            <td data-label="Plus bas 24h" class="market-mobile-extra p-3 text-gray-300">${escapeHtml(fmtPrice(c.low24h))}</td>
            <td data-label="Volume 24h" class="market-mobile-extra p-3 text-gray-300">${escapeHtml(fmtMoney(c.volume24h))}</td>
            <td data-label="Action" class="p-3 text-right">
                <button class="px-2.5 py-1 bg-amber-500 text-black font-bold rounded hover:bg-amber-400">Trader</button>
            </td>
        </tr>
    `).join('');
    filterMarketTable();
}

function filterMarketTable() {
    const query = (document.getElementById('market-search-input')?.value || '').toLowerCase();
    document.querySelectorAll('#markets-table-body tr').forEach(row => {
        row.style.display = row.innerText.toLowerCase().includes(query) ? '' : 'none';
    });
}

// ==========================================
// 11. PORTEFEUILLE
// ==========================================
function renderWalletTab() {
    const wallet = ownWallet();
    if (!wallet) {
        document.getElementById('wallet-total-est').innerText = '—';
        document.getElementById('wallet-pub-key-display').innerText = 'Portefeuille non accessible';
        document.getElementById('wallet-assets-rows').innerHTML = '';
        document.getElementById('wallet-assets-cards').innerHTML = '';
        return;
    }

    const total = walletTotalEur(wallet);
    document.getElementById('wallet-total-est').innerText = fmtMoney(total);
    document.getElementById('wallet-cash').innerText = fmtMoney(wallet.balance_eur);
    document.getElementById('wallet-pub-key-display').innerText = wallet.pub_key;

    const assets = [
        { symbol: 'EUR', name: 'Euro (espèces)', balance: wallet.balance_eur, valueEur: wallet.balance_eur, digits: 2, action: 'quickDeposit', actionValue: '1000', actionLabel: '+ Dépôt' },
        ...cryptos.map(crypto => {
            const balance = wallet[crypto.id.toLowerCase()] || 0;
            return {
                symbol: crypto.id,
                name: crypto.name,
                icon: crypto.icon,
                balance,
                valueEur: balance * crypto.price,
                digits: 4,
                action: 'openMarketPair',
                actionValue: crypto.id,
                actionLabel: 'Trader'
            };
        })
    ];
    const share = asset => (total > 0 ? asset.valueEur / total * 100 : 0);

    document.getElementById('wallet-assets-rows').innerHTML = assets.map(asset => `
        <tr>
            <td data-label="Actif" class="py-2.5 font-bold text-white">${escapeHtml(asset.icon || '€')} ${escapeHtml(asset.name)} (${escapeHtml(asset.symbol)})</td>
            <td data-label="Solde" class="py-2.5">${escapeHtml(fmtNumber(asset.balance, asset.digits))}</td>
            <td data-label="Valeur" class="py-2.5 text-gray-300">${escapeHtml(fmtMoney(asset.valueEur))}</td>
            <td data-label="Part" class="py-2.5 text-gray-400">${escapeHtml(fmtNumber(share(asset), 1))} %</td>
            <td data-label="Action" class="py-2.5 text-right">
                <button data-action="${asset.action}" data-value="${escapeHtml(asset.actionValue)}" class="text-amber-400 hover:underline">${escapeHtml(asset.actionLabel)}</button>
            </td>
        </tr>
    `).join('');

    const bar = document.getElementById('allocation-bar');
    bar.innerHTML = assets.map((asset, index) => `<span class="alloc-seg alloc-${index % 11}" data-w="${share(asset).toFixed(2)}" title="${escapeHtml(asset.symbol)}"></span>`).join('');
    bar.querySelectorAll('[data-w]').forEach(segment => {
        segment.style.width = `${segment.dataset.w}%`;
    });

    document.getElementById('wallet-assets-cards').innerHTML = assets.map(asset => `
        <article class="wallet-asset-card">
            <div class="wallet-asset-card__heading">
                <span>${escapeHtml(asset.name)} (${escapeHtml(asset.symbol)})</span>
                <span class="text-amber-400 font-mono">${escapeHtml(asset.symbol)}</span>
            </div>
            <div class="wallet-asset-card__metrics">
                <div class="wallet-asset-card__metric">
                    <span class="wallet-asset-card__label">Solde</span>
                    <strong class="wallet-asset-card__value">${escapeHtml(fmtNumber(asset.balance, asset.digits))} ${escapeHtml(asset.symbol)}</strong>
                </div>
                <div class="wallet-asset-card__metric">
                    <span class="wallet-asset-card__label">Valeur estimée</span>
                    <strong class="wallet-asset-card__value">${escapeHtml(fmtMoney(asset.valueEur))}</strong>
                </div>
            </div>
            <button data-action="${asset.action}" data-value="${escapeHtml(asset.actionValue)}" class="wallet-asset-card__action rounded bg-[#2b2f36] px-3 text-xs font-bold text-amber-400">
                ${escapeHtml(asset.actionLabel)}
            </button>
        </article>
    `).join('');
}

async function quickDeposit(amount) {
    try {
        db = await apiRequest('/api/demo/deposit', {
            method: 'POST',
            body: JSON.stringify({ amount })
        });
        applyMarketSnapshot(db.market);
        renderWalletTab();
        updateHeaderPortfolioBalance();
        calculateOrderSummary();
        showToast('Dépôt simulé', `+${fmtNumber(amount, 0)} € fictifs ajoutés au portefeuille.`, 'success');
    } catch (error) {
        showToast('Erreur de dépôt', error.message, 'error');
    }
}

// ==========================================
// 12. ADMIN : IDOR, INSPECTEUR DB, LAB
// ==========================================
async function runIdorCheck() {
    if (currentUser?.role !== 'SUPERADMIN') {
        showToast('Accès refusé', 'Ce test est réservé à l’administration.', 'error');
        return;
    }
    const requesterId = parseInt(document.getElementById('idor-requester-id').value, 10);
    const targetId = parseInt(document.getElementById('idor-target-id').value, 10);
    const result = document.getElementById('idor-result');
    if (!Number.isInteger(requesterId) || !Number.isInteger(targetId)) {
        result.innerText = 'Renseigne deux identifiants numériques.';
        return;
    }
    try {
        const response = await apiRequest('/api/admin/idor-check', {
            method: 'POST',
            body: JSON.stringify({ requester_id: requesterId, target_id: targetId })
        });
        const verdict = response.allowed ? 'AUTORISÉ' : 'BLOQUÉ';
        const text = `${response.requester.username} (${response.requester.role}) → portefeuille #${response.target_id} : ${verdict}`;
        result.innerText = text;
        result.className = `text-[11px] font-mono ${response.allowed ? 'text-amber-400' : 'text-pro-green'}`;
        showToast(response.allowed ? 'Accès autorisé' : 'IDOR bloqué', text, response.allowed ? 'warning' : 'success');
        logSiemEvent(response.allowed ? 'IDOR_CHECK_ALLOWED' : 'IDOR_CHECK_BLOCKED', text);
    } catch (error) {
        result.innerText = error.message;
        result.className = 'text-[11px] font-mono text-pro-red';
    }
}

function switchDbTable(tableName) {
    activeDbTable = tableName;
    document.querySelectorAll('#tab-database button[id^="db-tab-"]').forEach(button => {
        button.className = 'px-3 py-1.5 rounded font-bold bg-[#0b0e11] text-gray-400 hover:text-white';
    });
    document.getElementById(`db-tab-${tableName}`).className = 'px-3 py-1.5 rounded font-bold bg-amber-500 text-black';
    renderDbInspector();
}

function renderDbInspector() {
    const container = document.getElementById('db-table-output');
    const data = db[activeDbTable] || [];
    if (data.length === 0) {
        container.innerHTML = '<span class="text-gray-500">Table vide.</span>';
        return;
    }
    const keys = Object.keys(data[0]);
    container.innerHTML = `
        <table class="w-full text-left font-mono text-xs">
            <thead>
                <tr class="text-amber-400 border-b border-[#2b2f36] pb-2">
                    ${keys.map(k => `<th class="p-2">${escapeHtml(k)}</th>`).join('')}
                </tr>
            </thead>
            <tbody class="divide-y divide-[#2b2f36]/50 text-gray-300">
                ${data.map(row => `
                    <tr>
                        ${keys.map(k => `<td class="p-2 whitespace-nowrap">${escapeHtml(String(row[k]))}</td>`).join('')}
                    </tr>
                `).join('')}
            </tbody>
        </table>
    `;
}

function exportDbJson() {
    if (currentUser.role !== 'SUPERADMIN') {
        showToast('Accès refusé', 'Export réservé à l’administration.', 'error');
        return;
    }
    const { csrf_token: _token, ...exportable } = db;
    const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(exportable, null, 2));
    const anchor = document.createElement('a');
    anchor.setAttribute('href', dataStr);
    anchor.setAttribute('download', 'apex_pro_cyber_lab_db.json');
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    showToast('Export DB', 'Base de données exportée au format JSON.', 'info');
}

async function resetDbToDefault() {
    try {
        db = await apiRequest('/api/reset', { method: 'POST', body: '{}' });
        currentUser = db.users.find(user => user.id === currentUser.id) || currentUser;
        applyMarketSnapshot(db.market);
        renderHeaderUser();
        renderUserOrdersHistory();
        renderDbInspector();
        renderWalletTab();
        showToast('Base de données', 'Portefeuilles et transactions réinitialisés.', 'info');
    } catch (error) {
        showToast('Erreur de réinitialisation', error.message, 'error');
    }
}

function toggleGlobalSecurityMode() {
    const btn = document.getElementById('master-mode-btn');
    const simulationsAreOff = btn.innerText === 'SIMULATIONS INACTIVES';
    if (simulationsAreOff) {
        btn.innerText = 'SIMULATIONS ACTIVES';
        btn.className = 'px-3 py-1 rounded text-xs font-bold bg-purple-600 text-white';
        setAllVulns(true);
        showToast('Mode Cyber', 'Simulations pédagogiques activées ; les contrôles du serveur restent actifs.', 'warning');
    } else {
        btn.innerText = 'SIMULATIONS INACTIVES';
        btn.className = 'px-3 py-1 rounded text-xs font-bold bg-emerald-600 text-white';
        setAllVulns(false);
        showToast('Mode Cyber', 'Simulations désactivées ; les protections du serveur restent actives.', 'info');
    }
}

function setAllVulns(state) {
    ['idor', 'xss', 'sqli', 'csrf'].forEach(key => {
        vulns[key] = state;
        document.getElementById(`vuln-${key}-toggle`).checked = state;
    });
}

function toggleIndividualVuln(key, state) {
    vulns[key] = state;
    logSiemEvent('VULN_TOGGLE', `Simulation [${key.toUpperCase()}] : ${state ? 'ACTIVÉE' : 'DÉSACTIVÉE'}`);
}

async function triggerCsrfSimulation() {
    if (!vulns.csrf) {
        showToast('CSRF bloqué', 'Attaque CSRF bloquée par le jeton anti-CSRF.', 'error');
        logSiemEvent('CSRF_BLOCKED', 'Tentative de requête forgée bloquée.');
        return;
    }
    try {
        await apiRequest('/api/state', { method: 'PUT', body: JSON.stringify({}), skipCsrf: true });
        showToast('Protection CSRF inactive', 'La requête de simulation a été acceptée.', 'warning');
        logSiemEvent('CSRF_SIMULATION_ACCEPTED', 'La requête sans jeton a été acceptée.');
    } catch (error) {
        showToast('CSRF bloqué côté serveur', error.message, 'error');
        logSiemEvent('CSRF_BLOCKED', 'La requête de simulation sans jeton a été rejetée.');
    }
}

function logSiemEvent(type, details) {
    const entry = {
        id: Math.floor(Math.random() * 90000) + 10000,
        timestamp: new Date().toLocaleTimeString(),
        event: type,
        details
    };
    db.audit_logs.unshift(entry);

    const consoleEl = document.getElementById('cyber-siem-terminal');
    if (consoleEl) {
        const div = document.createElement('div');
        div.className = 'border-b border-[#2b2f36]/40 pb-0.5';
        div.innerHTML = `<span class="text-amber-400">[${escapeHtml(entry.timestamp)}]</span> <span class="text-purple-400 font-bold">${escapeHtml(entry.event)}</span>: ${escapeHtml(entry.details)}`;
        consoleEl.insertBefore(div, consoleEl.firstChild);
    }

    if (currentUser.role !== 'SUPERADMIN') return;
    apiRequest('/api/audit', {
        method: 'POST',
        body: JSON.stringify({ event: type, details })
    }).catch(error => {
        showToast('Erreur de journalisation', error.message, 'error');
    });
}

function clearAuditConsole() {
    document.getElementById('cyber-siem-terminal').innerHTML = '<div class="text-gray-500">Console effacée.</div>';
}

// ==========================================
// 13. AUTHENTIFICATION & UTILITAIRES
// ==========================================
async function apiRequest(path, options = {}) {
    const { skipCsrf, ...requestOptions } = options;
    const headers = { 'Content-Type': 'application/json', ...requestOptions.headers };
    if (!skipCsrf && requestOptions.method && requestOptions.method !== 'GET' && db && db.csrf_token) {
        headers['X-CSRF-Token'] = db.csrf_token;
    }
    const response = await fetch(path, { ...requestOptions, headers });
    let result = {};
    try { result = await response.json(); } catch (_error) { /* corps vide */ }
    if (!response.ok) {
        const error = new Error(result.error || `Erreur API (${response.status})`);
        error.status = response.status;
        throw error;
    }
    return result;
}

function showPageLoader(title, message) {
    const loader = document.getElementById('page-loader');
    document.getElementById('loader-title').innerText = title;
    document.getElementById('loader-message').innerText = message;
    document.getElementById('loader-error').classList.add('hidden');
    document.getElementById('loader-retry').classList.add('hidden');
    loader.querySelector('.loader-spinner').classList.remove('hidden');
    loader.classList.remove('is-hidden');
    loader.setAttribute('aria-busy', 'true');
}

function hidePageLoader() {
    const loader = document.getElementById('page-loader');
    loader.classList.add('is-hidden');
    loader.setAttribute('aria-busy', 'false');
}

function showLoaderError(error) {
    const loader = document.getElementById('page-loader');
    document.getElementById('loader-title').innerText = 'Connexion impossible';
    document.getElementById('loader-message').innerText = 'Le serveur ne peut pas fournir les données de l’application.';
    const errorMessage = document.getElementById('loader-error');
    errorMessage.innerText = error.message;
    errorMessage.classList.remove('hidden');
    document.getElementById('loader-retry').classList.remove('hidden');
    loader.querySelector('.loader-spinner').classList.add('hidden');
    loader.classList.remove('is-hidden');
    loader.setAttribute('aria-busy', 'false');
}

function openAuthModal() {
    document.getElementById('auth-modal').classList.remove('hidden');
    document.getElementById('auth-modal-close').classList.toggle('hidden', !currentUser);
}

function showAuthForm(formName) {
    const isLogin = formName !== 'register';
    document.getElementById('login-form').classList.toggle('hidden', !isLogin);
    document.getElementById('register-form').classList.toggle('hidden', isLogin);
    document.getElementById('auth-login-tab').className = isLogin
        ? 'rounded bg-amber-500 py-2 font-bold text-black'
        : 'rounded bg-[#0b0e11] py-2 font-bold text-gray-300';
    document.getElementById('auth-register-tab').className = isLogin
        ? 'rounded bg-[#0b0e11] py-2 font-bold text-gray-300'
        : 'rounded bg-amber-500 py-2 font-bold text-black';
}

function closeAuthModal() {
    if (!currentUser) return;
    document.getElementById('auth-modal').classList.add('hidden');
}

async function logout() {
    try {
        closeStream();
        await apiRequest('/api/logout', { method: 'POST', body: '{}' });
        window.location.reload();
    } catch (error) {
        connectStream();
        showToast('Erreur de déconnexion', error.message, 'error');
    }
}

async function handleLoginSubmit(e) {
    e.preventDefault();
    const username = document.getElementById('login-username').value;
    const password = document.getElementById('login-password').value;
    try {
        const result = await apiRequest('/api/login', {
            method: 'POST',
            body: JSON.stringify({ username, password })
        });
        closeStream();
        currentUser = result.user;
        db = result.state;
        initializeAuthenticatedApp();
        document.getElementById('login-password').value = '';
        closeAuthModal();
        if (vulns.sqli) {
            logSiemEvent('SQLI_SIMULATION_BLOCKED', 'La connexion utilise des requêtes paramétrées côté serveur.');
        }
        showToast('Connexion', `Bienvenue ${currentUser.username}`, 'success');
    } catch (error) {
        showToast('Connexion refusée', error.message, 'error');
    }
}

async function handleRegisterSubmit(e) {
    e.preventDefault();
    const username = document.getElementById('register-username').value;
    const email = document.getElementById('register-email').value;
    const passwordInput = document.getElementById('register-password');
    try {
        const result = await apiRequest('/api/register', {
            method: 'POST',
            body: JSON.stringify({ username, email, password: passwordInput.value })
        });
        closeStream();
        currentUser = result.user;
        db = result.state;
        initializeAuthenticatedApp();
        document.getElementById('register-form').reset();
        closeAuthModal();
        showToast('Inscription', `Bienvenue ${currentUser.username}`, 'success');
    } catch (error) {
        showToast('Inscription refusée', error.message, 'error');
    } finally {
        passwordInput.value = '';
    }
}

function escapeHtml(str) {
    if (str === null || str === undefined || str === '') return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

let toastTimer = null;
function showToast(title, body, type = 'info') {
    const toast = document.getElementById('toast-bar');
    const icon = document.getElementById('toast-icon');
    document.getElementById('toast-title').innerText = title;
    document.getElementById('toast-body').innerText = body;

    if (type === 'success') icon.className = 'text-pro-green text-base';
    else if (type === 'error') icon.className = 'text-pro-red text-base';
    else if (type === 'warning') icon.className = 'text-amber-400 text-base';
    else icon.className = 'text-pro-blue text-base';

    toast.classList.remove('translate-y-20', 'opacity-0');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
        toast.classList.add('translate-y-20', 'opacity-0');
    }, 3500);
}
