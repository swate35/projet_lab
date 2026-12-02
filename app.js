// ==========================================
        // 1. DATASET: 10 TOP ALTCOINS (NO BTC)
        // ==========================================
        let cryptos = [
            { id: 'ETH', name: 'Ethereum', symbol: 'ETH/USDT', icon: 'Ξ', price: 3540.20, change24h: 3.42, high24h: 3580.00, low24h: 3410.00, volume24h: 124500000, history: [3420, 3450, 3490, 3510, 3530, 3540.20] },
            { id: 'SOL', name: 'Solana', symbol: 'SOL/USDT', icon: '◎', price: 182.50, change24h: 6.15, high24h: 185.00, low24h: 171.20, volume24h: 89000000, history: [172, 175, 178, 180, 181, 182.50] },
            { id: 'ADA', name: 'Cardano', symbol: 'ADA/USDT', icon: '₳', price: 0.65, change24h: -0.80, high24h: 0.68, low24h: 0.63, volume24h: 24000000, history: [0.67, 0.66, 0.65, 0.66, 0.64, 0.65] },
            { id: 'XRP', name: 'Ripple', symbol: 'XRP/USDT', icon: '✕', price: 0.59, change24h: 1.10, high24h: 0.61, low24h: 0.57, volume24h: 45000000, history: [0.58, 0.58, 0.59, 0.59, 0.58, 0.59] },
            { id: 'DOT', name: 'Polkadot', symbol: 'DOT/USDT', icon: '●', price: 8.45, change24h: 2.30, high24h: 8.70, low24h: 8.15, volume24h: 18000000, history: [8.20, 8.30, 8.35, 8.40, 8.42, 8.45] },
            { id: 'AVAX', name: 'Avalanche', symbol: 'AVAX/USDT', icon: '▲', price: 38.90, change24h: 4.80, high24h: 39.50, low24h: 36.80, volume24h: 32000000, history: [37.0, 37.5, 38.0, 38.2, 38.6, 38.90] },
            { id: 'LINK', name: 'Chainlink', symbol: 'LINK/USDT', icon: '⬡', price: 17.20, change24h: -1.40, high24h: 17.80, low24h: 16.90, volume24h: 15000000, history: [17.5, 17.4, 17.3, 17.1, 17.2, 17.20] },
            { id: 'MATIC', name: 'Polygon', symbol: 'MATIC/USDT', icon: 'S', price: 0.74, change24h: 0.90, high24h: 0.76, low24h: 0.72, volume24h: 19000000, history: [0.73, 0.73, 0.74, 0.74, 0.73, 0.74] },
            { id: 'NEAR', name: 'NEAR Protocol', symbol: 'NEAR/USDT', icon: 'N', price: 6.80, change24h: 5.20, high24h: 7.00, low24h: 6.30, volume24h: 21000000, history: [6.4, 6.5, 6.6, 6.7, 6.75, 6.80] },
            { id: 'RNDR', name: 'Render', symbol: 'RNDR/USDT', icon: 'R', price: 9.15, change24h: 8.40, high24h: 9.40, low24h: 8.30, volume24h: 28000000, history: [8.4, 8.6, 8.8, 8.9, 9.0, 9.15] }
        ];

        let selectedPairId = 'ETH';
        let currentTradeSide = 'BUY'; // BUY or SELL
        let currentOrderMode = 'MARKET'; // MARKET or LIMIT
        let currentChartStyle = 'line'; // line or bar
        let activeDbTable = 'users';

        // Vulnerability state
        let vulns = { idor: false, xss: false, sqli: false, csrf: false };

        let db;
        let currentUser;
        let tradingChart = null;
        let marketRecentTrades = [];
        let marketPollInterval = null;
        let marketPollInFlight = false;
        let marketPollFailed = false;

        const uiActions = {
            switchTab: value => switchTab(value),
            showAuthForm: value => showAuthForm(value),
            togglePairDropdown: () => togglePairDropdown(),
            setTradeSide: value => setTradeSide(value),
            setOrderMode: value => setOrderMode(value),
            setOrderPercent: value => setOrderPercent(Number(value)),
            setTimeframe: value => setTimeframe(value),
            toggleChartType: value => toggleChartType(value),
            selectPair: value => selectPair(value),
            openMarketPair: value => {
                selectPair(value);
                switchTab('trading');
            },
            quickDepositUSDT: value => quickDepositUSDT(Number(value)),
            prefillConversion: value => prefillConversion(value),
            convertDemoCurrency: () => convertDemoCurrency(),
            testIdorWalletAccess: () => testIdorWalletAccess(),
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
        });
        document.addEventListener('submit', event => {
            const action = event.target.dataset.submitAction;
            if (action) {
                event.preventDefault();
                uiActions[action]?.(null, event.target, event);
            }
        });
        document.addEventListener('input', event => {
            if (event.target.dataset.inputAction === 'calculateOrderSummary') calculateOrderSummary();
            if (event.target.matches('#conversion-amount')) updateConversionPreview();
        });
        document.addEventListener('keyup', event => {
            if (event.target.dataset.keyupAction === 'filterMarketTable') filterMarketTable();
        });
        document.addEventListener('change', event => {
            if (event.target.dataset.changeAction === 'toggleIndividualVuln') {
                toggleIndividualVuln(event.target.dataset.vuln, event.target.checked);
            }
            if (event.target.matches('#conversion-from, #conversion-to')) updateConversionPreview();
        });

        // ==========================================
        // 2. INITIALIZATION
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
            renderHeaderUser();
            applyMarketSnapshot(db.market);
            renderPairDropdownItems();
            selectPair('ETH');
            if (!tradingChart) initTradingChart();
            renderOrderBook();
            renderLiveTradesStream();
            renderUserOrdersHistory();
            renderMarketsTable();
            renderWalletTab();
            renderDbInspector();
            if (!marketPollInterval) marketPollInterval = setInterval(refreshSharedMarket, 5000);
            logSiemEvent('EXCHANGE_READY', 'Moteur Spot ApexPro prêt.');
        }

        function applyMarketSnapshot(snapshot) {
            if (!snapshot || !Array.isArray(snapshot.assets) || !Array.isArray(snapshot.recent_trades)) {
                throw new Error('Données du marché partagées invalides.');
            }

            const assetsBySymbol = new Map(snapshot.assets.map(asset => [asset.symbol, asset]));
            cryptos = cryptos.map(crypto => {
                const asset = assetsBySymbol.get(crypto.id);
                const price = Number(asset?.price);
                const history = Array.isArray(asset?.history)
                    ? asset.history.map(point => ({
                        time: String(point.time),
                        price: Number(point.price)
                    })).filter(point => Number.isFinite(point.price) && point.price > 0)
                    : [];

                if (!asset || !Number.isFinite(price) || price <= 0 || history.length === 0) {
                    throw new Error(`Cours partagé incomplet pour ${crypto.id}.`);
                }

                return {
                    ...crypto,
                    name: asset.name,
                    price,
                    change24h: Number(asset.change24h),
                    high24h: Number(asset.high24h),
                    low24h: Number(asset.low24h),
                    volume24h: Number(asset.volume24h),
                    history
                };
            });
            marketRecentTrades = snapshot.recent_trades;

            const active = cryptos.find(crypto => crypto.id === selectedPairId);
            if (active) {
                updateHeaderStats(active);
                if (tradingChart) {
                    tradingChart.data.labels = active.history.map(point => point.time);
                    tradingChart.data.datasets[0].data = active.history.map(point => point.price);
                    tradingChart.update('none');
                }
            }

            renderPairDropdownItems();
            renderMarketsTable();
            renderLiveTradesStream();
            renderOrderBook();
            if (db && currentUser) {
                renderWalletTab();
                updateHeaderPortfolioBalance();
            }
            if (document.getElementById('order-amount-input')) calculateOrderSummary();
        }

        async function refreshSharedMarket() {
            if (marketPollInFlight) return;
            marketPollInFlight = true;
            try {
                const result = await apiRequest('/api/market');
                applyMarketSnapshot(result.market);
                marketPollFailed = false;
            } catch (error) {
                if (!marketPollFailed) {
                    showToast('Actualisation du marché impossible', error.message, 'error');
                }
                marketPollFailed = true;
            } finally {
                marketPollInFlight = false;
            }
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

        async function apiRequest(path, options = {}) {
            const { skipCsrf, ...requestOptions } = options;
            const headers = { 'Content-Type': 'application/json', ...requestOptions.headers };
            if (!skipCsrf && requestOptions.method && requestOptions.method !== 'GET' && db && db.csrf_token) {
                headers['X-CSRF-Token'] = db.csrf_token;
            }
            const response = await fetch(path, { ...requestOptions, headers });
            const result = await response.json();
            if (!response.ok) {
                const error = new Error(result.error || `Erreur API (${response.status})`);
                error.status = response.status;
                throw error;
            }
            return result;
        }

        async function resetDbToDefault() {
            try {
                db = await apiRequest('/api/reset', { method: 'POST', body: '{}' });
                currentUser = db.users.find(user => user.id === currentUser.id);
                applyMarketSnapshot(db.market);
                renderHeaderUser();
                renderUserOrdersHistory();
                renderDbInspector();
                renderWalletTab();
                showToast('Database', 'Base de données réinitialisée.', 'info');
                logSiemEvent('DB_RESET', 'Réinitialisation complète de la DB.');
            } catch (error) {
                showToast('Erreur de réinitialisation', error.message, 'error');
            }
        }

        // ==========================================
        // 3. UI TAB NAVIGATION
        // ==========================================
        function switchTab(tabId) {
            const targetTab = document.getElementById(`tab-${tabId}`);
            if (!targetTab) return;
            if (['database', 'cyber-lab'].includes(tabId) && currentUser.role !== 'SUPERADMIN') {
                showToast('Accès refusé', 'Cette page est réservée à l’administration.', 'error');
                return;
            }

            const activeTab = document.querySelector('.tab-content:not(.hidden)');
            if (activeTab === targetTab) return;

            const tabTitles = {
                trading: 'Marché Spot',
                markets: 'Marchés',
                history: 'Historique des transactions',
                wallet: 'Portefeuille',
                database: 'Inspecteur de base de données',
                'cyber-lab': 'Cyber Audit Lab'
            };
            showPageLoader(`Chargement : ${tabTitles[tabId] || 'page'}`, 'Préparation de votre espace...');

            window.setTimeout(() => {
                document.querySelectorAll('.tab-content').forEach(el => el.classList.add('hidden'));
                targetTab.classList.remove('hidden');

                document.querySelectorAll('.nav-btn').forEach(btn => {
                    const isActive = btn.dataset.value === tabId && tabId !== 'cyber-lab';
                    btn.classList.toggle('text-amber-400', isActive);
                    btn.classList.toggle('bg-[#2b2f36]', isActive);
                    btn.classList.toggle('text-gray-400', !isActive);
                    btn.dataset.active = String(isActive);
                });

                if (tabId === 'trading' && tradingChart) {
                    tradingChart.resize();
                }
                hidePageLoader();
            }, 220);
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
                    <div class="text-[10px] text-purple-400 font-mono">${currentUser.role}</div>
                </div>
                <button data-action="logout" class="px-2.5 py-1 bg-[#2b2f36] hover:bg-gray-700 text-gray-200 rounded text-xs font-bold">
                    <i class="fa-solid fa-right-from-bracket mr-1"></i>Déconnexion
                </button>
            `;
            updateHeaderPortfolioBalance();
        }

        function updateHeaderPortfolioBalance() {
            const wallet = db.wallets.find(w => w.user_id === currentUser.id);
            if (!wallet) return;

            const total = walletTotalInUsdt(wallet);
            document.getElementById('header-portfolio-balance').innerText = `$${total.toLocaleString(undefined, {minimumFractionDigits: 2})} USDT`;
        }

        function walletTotalInUsdt(wallet) {
            const rates = db.fiat_rates;
            let total = wallet.balance_usdt
                + wallet.balance_eur * rates.EUR
                + wallet.balance_usd * rates.USD;
            cryptos.forEach(crypto => {
                total += (wallet[crypto.id.toLowerCase()] || 0) * crypto.price;
            });
            return total;
        }

        // ==========================================
        // 4. PAIR SELECTOR & MARKET ENGINE
        // ==========================================
        function togglePairDropdown() {
            document.getElementById('pair-dropdown').classList.toggle('hidden');
        }

        function renderPairDropdownItems() {
            const container = document.getElementById('pair-list-items');
            container.innerHTML = cryptos.map(c => `
                <div data-action="selectPair" data-value="${c.id}" class="flex items-center justify-between p-2 rounded hover:bg-[#2b2f36] cursor-pointer text-xs">
                    <div class="flex items-center space-x-2">
                        <span class="font-bold text-amber-400 font-mono">${c.icon}</span>
                        <span class="font-bold text-white font-mono">${c.symbol}</span>
                    </div>
                    <div class="text-right font-mono">
                        <div class="text-white font-bold">$${c.price.toFixed(2)}</div>
                        <div class="text-[10px] ${c.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}">${c.change24h >= 0 ? '+' : ''}${c.change24h.toFixed(2)}%</div>
                    </div>
                </div>
            `).join('');
        }

        function selectPair(id) {
            selectedPairId = id;
            const c = cryptos.find(x => x.id === id);
            if (!c) return;

            document.getElementById('header-pair-icon').innerText = c.icon;
            document.getElementById('header-pair-name').innerText = c.symbol;
            document.getElementById('chart-title').innerText = `${c.symbol} Spot Chart`;
            document.getElementById('trade-symbol-label').innerText = c.id;
            document.getElementById('btn-order-label').innerText = `${currentTradeSide === 'BUY' ? 'Acheter' : 'Vendre'} ${c.id}`;

            updateHeaderStats(c);
            document.getElementById('pair-dropdown').classList.add('hidden');
            
            if (tradingChart) {
                tradingChart.data.labels = c.history.map(point => point.time);
                tradingChart.data.datasets[0].data = c.history.map(point => point.price);
                tradingChart.update();
            }

            renderOrderBook();
            calculateOrderSummary();
        }

        function updateHeaderStats(c) {
            document.getElementById('stat-price').innerText = `$${c.price.toFixed(2)}`;
            document.getElementById('stat-change').innerText = `${c.change24h >= 0 ? '+' : ''}${c.change24h.toFixed(2)}%`;
            document.getElementById('stat-change').className = `font-bold ml-1 ${c.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}`;
            document.getElementById('stat-high').innerText = `$${c.high24h.toFixed(2)}`;
            document.getElementById('stat-low').innerText = `$${c.low24h.toFixed(2)}`;
            document.getElementById('stat-volume').innerText = `$${(c.volume24h / 1000000).toFixed(2)}M`;
        }

        // ==========================================
        // 5. CHART ENGINE (CHART.JS)
        // ==========================================
        function initTradingChart() {
            const ctx = document.getElementById('mainTradingChart').getContext('2d');
            const c = cryptos.find(x => x.id === selectedPairId);

            tradingChart = new Chart(ctx, {
                type: 'line',
                data: {
                    labels: c ? c.history.map(point => point.time) : [],
                    datasets: [{
                        label: 'Prix Spot (USDT)',
                        data: c ? c.history.map(point => point.price) : [],
                        borderColor: '#0ecb81',
                        backgroundColor: 'rgba(14, 203, 129, 0.08)',
                        fill: true,
                        tension: 0.25,
                        borderWidth: 2
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: {
                            grid: { color: '#2b2f36' },
                            ticks: {
                                color: '#848e9c',
                                maxTicksLimit: window.innerWidth < 640 ? 4 : 8
                            }
                        },
                        y: {
                            grid: { color: '#2b2f36' },
                            ticks: { color: '#848e9c', maxTicksLimit: 5 }
                        }
                    }
                }
            });
        }

        function toggleChartType(style) {
            currentChartStyle = style;
            if (style === 'line') {
                tradingChart.config.type = 'line';
                document.getElementById('btn-chart-line').className = 'px-2.5 py-1 rounded bg-[#2b2f36] text-amber-400 text-xs font-bold';
                document.getElementById('btn-chart-candle').className = 'px-2.5 py-1 rounded bg-[#0b0e11] text-gray-400 hover:text-white text-xs';
            } else {
                tradingChart.config.type = 'bar';
                document.getElementById('btn-chart-candle').className = 'px-2.5 py-1 rounded bg-[#2b2f36] text-amber-400 text-xs font-bold';
                document.getElementById('btn-chart-line').className = 'px-2.5 py-1 rounded bg-[#0b0e11] text-gray-400 hover:text-white text-xs';
            }
            tradingChart.update();
        }

        function setTimeframe(tf) {
            document.querySelectorAll('.tf-btn').forEach(b => {
                b.className = 'tf-btn text-[10px] px-2 py-1 rounded text-gray-400 hover:text-white';
            });
            event.target.className = 'tf-btn text-[10px] px-2 py-1 rounded bg-amber-500 text-black font-bold';
            showToast('Chart Timeframe', `Période changée à ${tf}`, 'info');
        }

        // ==========================================
        // 6. ORDER BOOK & TRADES STREAM
        // ==========================================
        function renderOrderBook() {
            const c = cryptos.find(x => x.id === selectedPairId);
            if (!c) return;

            let asksHtml = '';
            let bidsHtml = '';

            for (let i = 4; i >= 1; i--) {
                const price = c.price * (1 + (i * 0.0008));
                const size = (Math.random() * 2.5 + 0.1).toFixed(3);
                asksHtml += `
                    <div class="grid grid-cols-3 text-pro-red hover:bg-[#2b2f36]/40 cursor-pointer">
                        <span class="text-left font-bold">$${price.toFixed(2)}</span>
                        <span>${size}</span>
                        <span>$${(price * size).toFixed(0)}</span>
                    </div>
                `;
            }

            for (let i = 1; i <= 4; i++) {
                const price = c.price * (1 - (i * 0.0008));
                const size = (Math.random() * 2.5 + 0.1).toFixed(3);
                bidsHtml += `
                    <div class="grid grid-cols-3 text-pro-green hover:bg-[#2b2f36]/40 cursor-pointer">
                        <span class="text-left font-bold">$${price.toFixed(2)}</span>
                        <span>${size}</span>
                        <span>$${(price * size).toFixed(0)}</span>
                    </div>
                `;
            }

            document.getElementById('orderbook-asks-container').innerHTML = asksHtml;
            document.getElementById('orderbook-middle-price').innerHTML = `
                <span>$${c.price.toFixed(2)}</span>
                <span class="text-[10px] text-gray-400 font-normal">Spread: 0.02</span>
            `;
            document.getElementById('orderbook-bids-container').innerHTML = bidsHtml;
        }

        function renderLiveTradesStream() {
            const container = document.getElementById('live-market-trades');
            const pair = `${selectedPairId}/USDT`;
            const recentTrades = marketRecentTrades
                .filter(trade => trade.pair === pair)
                .slice(0, 8);

            if (recentTrades.length === 0) {
                container.innerHTML = '<div class="text-[11px] text-gray-500 text-center py-3">Aucune transaction récente sur cette paire</div>';
                return;
            }

            container.innerHTML = recentTrades.map(trade => `
                <div class="grid grid-cols-3 text-[11px] ${trade.side === 'BUY' ? 'text-pro-green' : 'text-pro-red'}">
                    <span class="text-left">$${Number(trade.price).toFixed(2)}</span>
                    <span>${Number(trade.amount).toFixed(4)} ${escapeHtml(selectedPairId)}</span>
                    <span class="text-gray-500 text-right">${escapeHtml(trade.timestamp)}</span>
                </div>
            `).join('');
        }

        // ==========================================
        // 7. TRADING EXECUTION FORM & LOGIC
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
            calculateOrderSummary();
        }

        function setOrderMode(mode) {
            currentOrderMode = mode;
            const group = document.getElementById('limit-price-group');
            if (mode === 'LIMIT') {
                group.classList.remove('hidden');
                document.getElementById('btn-mode-limit').className = 'px-2.5 py-1 rounded bg-[#2b2f36] text-amber-400 font-bold';
                document.getElementById('btn-mode-market').className = 'px-2.5 py-1 rounded bg-[#0b0e11] text-gray-400 hover:text-white';
            } else {
                group.classList.add('hidden');
                document.getElementById('btn-mode-market').className = 'px-2.5 py-1 rounded bg-[#2b2f36] text-amber-400 font-bold';
                document.getElementById('btn-mode-limit').className = 'px-2.5 py-1 rounded bg-[#0b0e11] text-gray-400 hover:text-white';
            }
            calculateOrderSummary();
        }

        function setOrderPercent(pct) {
            const wallet = db.wallets.find(w => w.user_id === currentUser.id);
            const c = cryptos.find(x => x.id === selectedPairId);
            if (!wallet || !c) return;

            if (currentTradeSide === 'BUY') {
                const maxUsdt = wallet.balance_usdt * pct;
                const qty = maxUsdt / c.price;
                document.getElementById('order-amount-input').value = qty.toFixed(4);
            } else {
                const bal = wallet[selectedPairId.toLowerCase()] || 0;
                document.getElementById('order-amount-input').value = (bal * pct).toFixed(4);
            }
            calculateOrderSummary();
        }

        function calculateOrderSummary() {
            const c = cryptos.find(x => x.id === selectedPairId);
            const wallet = db.wallets.find(w => w.user_id === currentUser.id);
            const amount = parseFloat(document.getElementById('order-amount-input').value) || 0;

            if (!c || !wallet) return;

            const unitPrice = currentOrderMode === 'LIMIT' ? (parseFloat(document.getElementById('order-limit-price').value) || c.price) : c.price;
            const total = amount * unitPrice;
            const fee = total * 0.001; // 0.1%

            document.getElementById('summary-fee').innerText = `${fee.toFixed(2)} USDT`;
            document.getElementById('summary-total').innerText = `${total.toFixed(2)} USDT`;

            if (currentTradeSide === 'BUY') {
                document.getElementById('trade-avail-bal').innerText = `${wallet.balance_usdt.toFixed(2)} USDT`;
            } else {
                const coinBal = wallet[selectedPairId.toLowerCase()] || 0;
                document.getElementById('trade-avail-bal').innerText = `${coinBal.toFixed(4)} ${selectedPairId}`;
            }
        }

        async function handleTradeSubmission(e) {
            e.preventDefault();

            const amount = parseFloat(document.getElementById('order-amount-input').value);
            const noteVal = document.getElementById('order-note-input').value;
            const c = cryptos.find(x => x.id === selectedPairId);
            const wallet = db.wallets.find(w => w.user_id === currentUser.id);

            if (!wallet || !c || isNaN(amount) || amount <= 0) {
                showToast('Erreur Ordre', 'Saisissez un montant valide.', 'error');
                return;
            }

            // La note est stockée brute ; elle est échappée uniquement à l'affichage.
            const finalNote = noteVal;
            if (vulns.xss) {
                logSiemEvent('XSS_SIMULATION_BLOCKED', 'Note échappée à l’affichage, jamais interprétée comme HTML.');
            }

            try {
                db = await apiRequest('/api/trade', {
                    method: 'POST',
                    body: JSON.stringify({
                        pair: `${c.id}/USDT`,
                        side: currentTradeSide,
                        amount,
                        note: finalNote
                    })
                });
                applyMarketSnapshot(db.market);
                renderUserOrdersHistory();
                renderWalletTab();
                updateHeaderPortfolioBalance();
                calculateOrderSummary();
                showToast('Ordre simulé exécuté', `${currentTradeSide === 'BUY' ? 'Achat' : 'Vente'} de ${amount} ${c.id} réussi.`, 'success');
                document.getElementById('order-amount-input').value = '';
                document.getElementById('order-note-input').value = '';
            } catch (error) {
                showToast('Ordre refusé', error.message, 'error');
            }
        }

        function renderUserOrdersHistory() {
            const container = document.getElementById('user-order-history');
            const userTxs = db.transactions.filter(t => t.user_id === currentUser.id);

            document.getElementById('user-tx-count').innerText = `${userTxs.length} Ordres`;

            if (userTxs.length === 0) {
                container.innerHTML = '<div class="text-[11px] text-gray-500 text-center py-3">Aucun ordre récent</div>';
                return;
            }

            container.innerHTML = userTxs.map(t => `
                <div class="bg-[#0b0e11] p-2 rounded border border-[#2b2f36] text-[11px] flex justify-between items-center">
                    <div>
                        <div class="flex items-center space-x-2">
                            <span class="font-bold ${t.side === 'BUY' ? 'text-pro-green' : 'text-pro-red'}">${t.side}</span>
                            <span class="text-white">${t.pair}</span>
                        </div>
                        <div class="text-[10px] text-gray-500">${t.timestamp}</div>
                        <div class="text-[10px] text-purple-300 italic">${escapeHtml(t.note)}</div>
                    </div>
                    <div class="text-right">
                        <div class="text-gray-200 font-bold">${t.amount} @ $${t.price.toFixed(2)}</div>
                        <div class="text-[10px] text-gray-400">$${t.total.toFixed(2)} USDT</div>
                    </div>
                </div>
            `).join('');
        }

        // ==========================================
        // 8. MARKETS TABLE TAB
        // ==========================================
        function renderMarketsTable() {
            const tbody = document.getElementById('markets-table-body');
            tbody.innerHTML = cryptos.map(c => `
                <tr class="hover:bg-[#2b2f36]/40 cursor-pointer" data-action="openMarketPair" data-value="${c.id}">
                    <td data-label="Paire / crypto" class="p-3 font-bold text-white flex items-center space-x-2">
                        <span class="text-amber-400 font-mono text-sm">${c.icon}</span>
                        <span>${c.name} (${c.id}/USDT)</span>
                    </td>
                    <td data-label="Cours" class="p-3 text-white font-bold">$${c.price.toFixed(2)}</td>
                    <td data-label="Variation 24h" class="p-3 font-bold ${c.change24h >= 0 ? 'text-pro-green' : 'text-pro-red'}">
                        ${c.change24h >= 0 ? '+' : ''}${c.change24h.toFixed(2)}%
                    </td>
                    <td data-label="Plus haut 24h" class="market-mobile-extra p-3 text-gray-300">$${c.high24h.toFixed(2)}</td>
                    <td data-label="Plus bas 24h" class="market-mobile-extra p-3 text-gray-300">$${c.low24h.toFixed(2)}</td>
                    <td data-label="Volume 24h (USDT)" class="market-mobile-extra p-3 text-gray-300">$${(c.volume24h / 1000000).toFixed(2)}M</td>
                    <td data-label="Action" class="p-3 text-right">
                        <button class="px-2.5 py-1 bg-amber-500 text-black font-bold rounded hover:bg-amber-400">Trade</button>
                    </td>
                </tr>
            `).join('');
        }

        function filterMarketTable() {
            const query = document.getElementById('market-search-input').value.toLowerCase();
            const rows = document.querySelectorAll('#markets-table-body tr');
            rows.forEach(r => {
                const text = r.innerText.toLowerCase();
                r.style.display = text.includes(query) ? '' : 'none';
            });
        }

        // ==========================================
        // 9. WALLET & IDOR INSPECTOR
        // ==========================================
        function renderWalletTab() {
            displayWalletForUser(currentUser.id);
        }

        function displayWalletForUser(userId) {
            const wallet = db.wallets.find(w => w.user_id === userId);
            if (!wallet) {
                document.getElementById('wallet-total-est').innerText = 'Accès refusé';
                document.getElementById('wallet-pub-key-display').innerText = 'Portefeuille non accessible';
                document.getElementById('wallet-assets-rows').innerHTML = '';
                document.getElementById('wallet-assets-cards').innerHTML = '';
                return;
            }

            const totalEst = walletTotalInUsdt(wallet);

            document.getElementById('wallet-total-est').innerText = `$${totalEst.toLocaleString(undefined, {minimumFractionDigits: 2})}`;
            document.getElementById('wallet-pub-key-display').innerText = wallet.pub_key;

            const tbody = document.getElementById('wallet-assets-rows');
            let rowsHtml = `
                <tr>
                    <td data-label="Actif" class="py-2.5 font-bold text-white flex items-center"><span class="w-2 h-2 rounded-full bg-emerald-400 mr-2"></span>USDT (Tether)</td>
                    <td data-label="Solde" class="py-2.5">${wallet.balance_usdt.toFixed(2)}</td>
                    <td data-label="Valeur" class="py-2.5 text-gray-300">$${wallet.balance_usdt.toFixed(2)}</td>
                    <td data-label="Action" class="py-2.5 text-right space-x-2">
                        <button data-action="quickDepositUSDT" data-value="500" class="text-amber-400 hover:underline">+ Dépôt</button>
                        <button data-action="prefillConversion" data-value="USDT" class="text-amber-400 hover:underline">Convertir</button>
                    </td>
                </tr>
            `;

            const fiatAssets = [
                { symbol: 'EUR', name: 'Euro', balance: wallet.balance_eur, rate: db.fiat_rates.EUR },
                { symbol: 'USD', name: 'Dollar américain', balance: wallet.balance_usd, rate: db.fiat_rates.USD }
            ];
            fiatAssets.forEach(asset => {
                rowsHtml += `
                    <tr>
                        <td data-label="Actif" class="py-2.5 font-bold text-white">${escapeHtml(asset.name)} (${asset.symbol})</td>
                        <td data-label="Solde" class="py-2.5">${asset.balance.toFixed(2)} ${asset.symbol}</td>
                        <td data-label="Valeur estimée (USDT)" class="py-2.5 text-gray-300">${(asset.balance * asset.rate).toFixed(2)} USDT</td>
                        <td data-label="Action" class="py-2.5 text-right">
                            <button data-action="prefillConversion" data-value="${asset.symbol}" class="text-amber-400 hover:underline">Convertir</button>
                        </td>
                    </tr>
                `;
            });

            cryptos.forEach(c => {
                const bal = wallet[c.id.toLowerCase()] || 0;
                const val = bal * c.price;
                rowsHtml += `
                    <tr>
                        <td data-label="Actif" class="py-2.5 font-bold text-white">${c.icon} ${c.name} (${c.id})</td>
                        <td data-label="Solde" class="py-2.5">${bal.toFixed(4)}</td>
                        <td data-label="Valeur" class="py-2.5 text-gray-300">$${val.toFixed(2)}</td>
                        <td data-label="Action" class="py-2.5 text-right">
                            <button data-action="openMarketPair" data-value="${c.id}" class="text-purple-400 hover:underline">Trader</button>
                        </td>
                    </tr>
                `;
            });

            tbody.innerHTML = rowsHtml;

            const walletAssets = [
                {
                    symbol: 'USDT',
                    name: 'Tether',
                    balance: wallet.balance_usdt.toFixed(2),
                    value: wallet.balance_usdt.toFixed(2),
                    valueUnit: 'USDT',
                    action: 'prefillConversion',
                    actionValue: 'USDT',
                    actionLabel: 'Convertir'
                },
                ...fiatAssets.map(asset => ({
                    symbol: asset.symbol,
                    name: asset.name,
                    balance: asset.balance.toFixed(2),
                    value: (asset.balance * asset.rate).toFixed(2),
                    valueUnit: 'USDT',
                    action: 'prefillConversion',
                    actionValue: asset.symbol,
                    actionLabel: 'Convertir'
                })),
                ...cryptos.map(crypto => ({
                    symbol: crypto.id,
                    name: crypto.name,
                    balance: (wallet[crypto.id.toLowerCase()] || 0).toFixed(4),
                    value: ((wallet[crypto.id.toLowerCase()] || 0) * crypto.price).toFixed(2),
                    valueUnit: 'USDT',
                    action: 'openMarketPair',
                    actionValue: crypto.id,
                    actionLabel: 'Trader'
                }))
            ];
            document.getElementById('wallet-assets-cards').innerHTML = walletAssets.map(asset => `
                <article class="wallet-asset-card">
                    <div class="wallet-asset-card__heading">
                        <span>${escapeHtml(asset.name)} (${escapeHtml(asset.symbol)})</span>
                        <span class="text-amber-400 font-mono">${escapeHtml(asset.symbol)}</span>
                    </div>
                    <div class="wallet-asset-card__metrics">
                        <div class="wallet-asset-card__metric">
                            <span class="wallet-asset-card__label">Solde</span>
                            <strong class="wallet-asset-card__value">${asset.balance} ${escapeHtml(asset.symbol)}</strong>
                        </div>
                        <div class="wallet-asset-card__metric">
                            <span class="wallet-asset-card__label">Valeur estimée</span>
                            <strong class="wallet-asset-card__value">${asset.value} ${escapeHtml(asset.valueUnit)}</strong>
                        </div>
                    </div>
                    <button data-action="${asset.action}" data-value="${escapeHtml(asset.actionValue)}" class="wallet-asset-card__action rounded bg-[#2b2f36] px-3 text-xs font-bold text-amber-400">
                        ${escapeHtml(asset.actionLabel)}
                    </button>
                </article>
            `).join('');
            updateConversionPreview();
        }

        function updateConversionPreview() {
            const from = document.getElementById('conversion-from');
            const to = document.getElementById('conversion-to');
            const amountInput = document.getElementById('conversion-amount');
            if (!from || !to || !amountInput || !db?.fiat_rates) return;

            const wallet = db.wallets.find(w => w.user_id === currentUser.id);
            if (!wallet) return;
            const source = from.value;
            const target = to.value;
            const rates = db.fiat_rates;
            const amount = Number(amountInput.value);
            const balanceField = {
                USDT: 'balance_usdt',
                EUR: 'balance_eur',
                USD: 'balance_usd'
            }[source];
            const available = wallet[balanceField];
            const sourceRate = rates[source];
            const targetRate = rates[target];
            const preview = amount * sourceRate / targetRate;
            const cents = amount * 100;
            const valid = source !== target
                && Number.isFinite(amount)
                && amount >= 0.01
                && Math.abs(cents - Math.round(cents)) < 1e-8
                && amount <= available;

            document.getElementById('conversion-available').innerText = `${available.toFixed(2)} ${source}`;
            document.getElementById('conversion-rate').innerText =
                `Taux simulé : 1 ${source} = ${(sourceRate / targetRate).toFixed(4)} ${target}`;
            document.getElementById('conversion-preview').innerText =
                `${Number.isFinite(preview) ? preview.toFixed(2) : '0.00'} ${target}`;
            document.getElementById('conversion-submit').disabled = !valid;
        }

        function prefillConversion(source) {
            const from = document.getElementById('conversion-from');
            const to = document.getElementById('conversion-to');
            from.value = source;
            to.value = source === 'USDT' ? 'EUR' : 'USDT';
            updateConversionPreview();
            document.getElementById('conversion-amount').focus();
        }

        async function convertDemoCurrency() {
            const from = document.getElementById('conversion-from').value;
            const to = document.getElementById('conversion-to').value;
            const amount = Number(document.getElementById('conversion-amount').value);
            try {
                db = await apiRequest('/api/demo/convert', {
                    method: 'POST',
                    body: JSON.stringify({
                        from_currency: from,
                        to_currency: to,
                        amount
                    })
                });
                applyMarketSnapshot(db.market);
                updateHeaderPortfolioBalance();
                calculateOrderSummary();
                showToast(
                    'Conversion simulée',
                    `${amount.toFixed(2)} ${from} convertis en ${to}.`,
                    'success'
                );
            } catch (error) {
                showToast('Erreur de conversion', error.message, 'error');
            }
        }

        async function quickDepositUSDT(amount) {
            try {
                db = await apiRequest('/api/demo/deposit', {
                    method: 'POST',
                    body: JSON.stringify({ amount })
                });
                applyMarketSnapshot(db.market);
                renderWalletTab();
                updateHeaderPortfolioBalance();
                calculateOrderSummary();
                showToast('Dépôt simulé', `+${amount} USDT fictifs ajoutés au portefeuille.`, 'success');
            } catch (error) {
                showToast('Erreur de dépôt', error.message, 'error');
            }
        }

        function testIdorWalletAccess() {
            const targetId = parseInt(document.getElementById('idor-input-user-id').value);
            if (targetId !== currentUser.id) {
                const event = vulns.idor ? 'IDOR_SIMULATION_BLOCKED' : 'IDOR_BLOCKED';
                showToast(
                    'Accès refusé',
                    'Le serveur isole les portefeuilles : cette simulation ne révèle aucune donnée client.',
                    'error'
                );
                logSiemEvent(event, `Tentative de lecture du portefeuille utilisateur ${targetId}`);
                return;
            }

            displayWalletForUser(targetId);
        }

        // ==========================================
        // 10. DB INSPECTOR & JSON EXPORT
        // ==========================================
        function switchDbTable(tableName) {
            activeDbTable = tableName;
            document.querySelectorAll('#tab-database button[id^="db-tab-"]').forEach(b => {
                b.className = 'px-3 py-1.5 rounded font-bold bg-[#0b0e11] text-gray-400 hover:text-white';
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
            let tableHtml = `
                <table class="w-full text-left font-mono text-xs">
                    <thead>
                        <tr class="text-amber-400 border-b border-[#2b2f36] pb-2">
                            ${keys.map(k => `<th class="p-2">${k}</th>`).join('')}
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

            container.innerHTML = tableHtml;
        }

        function exportDbJson() {
            if (currentUser.role !== 'SUPERADMIN') {
                showToast('Accès refusé', 'Export réservé à l’administration.', 'error');
                return;
            }
            const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(db, null, 2));
            const dlAnchor = document.createElement('a');
            dlAnchor.setAttribute("href", dataStr);
            dlAnchor.setAttribute("download", "apex_pro_cyber_lab_db.json");
            document.body.appendChild(dlAnchor);
            dlAnchor.click();
            dlAnchor.remove();
            showToast('Export DB', 'Base de données exportée au format JSON.', 'info');
        }

        // ==========================================
        // 11. CYBER SECURITY LAB ENGINE & SIEM
        // ==========================================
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
            vulns.idor = state;
            vulns.xss = state;
            vulns.sqli = state;
            vulns.csrf = state;

            document.getElementById('vuln-idor-toggle').checked = state;
            document.getElementById('vuln-xss-toggle').checked = state;
            document.getElementById('vuln-sqli-toggle').checked = state;
            document.getElementById('vuln-csrf-toggle').checked = state;
        }

        function toggleIndividualVuln(key, state) {
            vulns[key] = state;
            logSiemEvent('VULN_TOGGLE', `Simulation [${key.toUpperCase()}] : ${state ? 'ACTIVÉE' : 'DÉSACTIVÉE'}`);
        }

        async function triggerCsrfSimulation() {
            if (!vulns.csrf) {
                showToast('CSRF Bloqué', 'Attaque CSRF bloquée par le jeton Anti-CSRF.', 'error');
                logSiemEvent('CSRF_BLOCKED', 'Tentative de requête forgee bloquée.');
            } else {
                try {
                    await apiRequest('/api/state', {
                        method: 'PUT',
                        body: JSON.stringify(db),
                        skipCsrf: true
                    });
                    showToast('Protection CSRF inactive', 'La requête de simulation a été acceptée.', 'warning');
                    logSiemEvent('CSRF_SIMULATION_ACCEPTED', 'La requête sans jeton a été acceptée.');
                } catch (error) {
                    showToast('CSRF bloqué côté serveur', error.message, 'error');
                    logSiemEvent('CSRF_BLOCKED', 'La requête de simulation sans jeton a été rejetée.');
                }
            }
        }

        function logSiemEvent(type, details) {
            const entry = {
                id: Math.floor(Math.random() * 90000) + 10000,
                timestamp: new Date().toLocaleTimeString(),
                event: type,
                details: details
            };
            db.audit_logs.unshift(entry);

            const consoleEl = document.getElementById('cyber-siem-terminal');
            if (consoleEl) {
                const div = document.createElement('div');
                div.className = 'border-b border-[#2b2f36]/40 pb-0.5';
                div.innerHTML = `<span class="text-amber-400">[${entry.timestamp}]</span> <span class="text-purple-400 font-bold">${entry.event}</span>: ${escapeHtml(entry.details)}`;
                consoleEl.insertBefore(div, consoleEl.firstChild);
            }

            if (currentUser.role !== 'SUPERADMIN') return;

            apiRequest('/api/audit', {
                method: 'POST',
                body: JSON.stringify({ event: type, details })
            }).then(savedEntry => {
                db.audit_logs = db.audit_logs.filter(item => item.id !== entry.id);
                db.audit_logs.unshift(savedEntry);
                renderDbInspector();
            }).catch(error => {
                showToast('Erreur de journalisation', error.message, 'error');
            });
        }

        function clearAuditConsole() {
            document.getElementById('cyber-siem-terminal').innerHTML = '<div class="text-gray-500">Console effacée.</div>';
        }

        // ==========================================
        // 12. AUTHENTICATION & UTILITY HELPERS
        // ==========================================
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
                await apiRequest('/api/logout', { method: 'POST', body: '{}' });
                window.location.reload();
            } catch (error) {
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
            if (!str) return '';
            return String(str)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#039;");
        }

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
            setTimeout(() => {
                toast.classList.add('translate-y-20', 'opacity-0');
            }, 3500);
        }
