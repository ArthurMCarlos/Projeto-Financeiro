// Global variables
let currentUser = null;
let transactions = [];
let categories = [];
let incomes = [];
let budgets = [];
let accounts = [];
let goals = [];
let charts = {};

// API Base URL — usa a origem atual para funcionar em dev e produção
const API_BASE = window.location.origin;

// ── Proteção XSS — sempre usar em campos vindos da API antes de innerHTML ───
function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#x27;');
}
// =====================================================
// KEEP-ALIVE MANAGER
// Mantém a conexão ativa com o servidor e banco de dados
// =====================================================

class KeepAliveManager {
    constructor() {
        this.pingInterval = 5 * 60 * 1000; // 5 minutos
        this.healthEndpoint = '/health';
        this.isRunning = false;
        this.timerId = null;
        this.retryCount = 0;
        this.maxRetries = 3;
        this.retryDelay = 30000; // 30 segundos entre tentativas
    }

    // Inicia o keep-alive
    start() {
        if (this.isRunning) {
            console.log('KeepAlive já está ativo');
            return;
        }

        console.log('🔄 Iniciando KeepAlive Manager...');
        this.isRunning = true;
        this.retryCount = 0;

        // Faz uma requisição imediata
        this.ping();

        // Configura o intervalo para requisições periódicas
        this.timerId = setInterval(() => {
            this.ping();
        }, this.pingInterval);

        console.log(`✅ KeepAlive ativo - ping a cada ${this.pingInterval / 60000} minutos`);
    }

    // Para o keep-alive
    stop() {
        if (!this.isRunning) {
            return;
        }

        console.log('⏹️ Parando KeepAlive Manager...');
        this.isRunning = false;

        if (this.timerId) {
            clearInterval(this.timerId);
            this.timerId = null;
        }
    }

    // Faz uma requisição de health check
    async ping() {
        try {
            const token = localStorage.getItem('token');

            const response = await fetch(`${API_BASE}${this.healthEndpoint}`, {
                method: 'GET',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${token || ''}`
                }
            });

            if (response.ok) {
                const data = await response.json();
                this.retryCount = 0; // Reset retry count on success
                console.log(`💓 KeepAlive: ${data.message || 'Servidor ativo'} - ${new Date().toLocaleTimeString('pt-BR')}`);
            } else if (response.status === 401) {
                // Token expirado, mas o servidor está ativo
                console.log('💓 KeepAlive: Servidor ativo (token expirado)');
                this.retryCount = 0;
            } else {
                console.warn('KeepAlive: Resposta inesperada do servidor');
                this.handleError();
            }
        } catch (error) {
            console.error('❌ KeepAlive: Erro ao fazer ping', error.message);
            this.handleError();
        }
    }

    // Lida com erros de conexão
    handleError() {
        this.retryCount++;

        if (this.retryCount <= this.maxRetries) {
            console.log(`🔄 KeepAlive: Tentativa ${this.retryCount}/${this.maxRetries} - tentando novamente em ${this.retryDelay / 1000}s...`);

            setTimeout(() => {
                this.ping();
            }, this.retryDelay);
        } else {
            console.error('❌ KeepAlive: Número máximo de tentativas atingido. O serviço pode estar indisponível.');
            this.retryCount = 0; // Reset para tentar novamente no próximo intervalo
        }
    }
}

// Instância global do KeepAliveManager
const keepAliveManager = new KeepAliveManager();

// Initialize app
document.addEventListener('DOMContentLoaded', function() {
    initializeApp();
});

async function initializeApp() {
    const reviewOnly = new URLSearchParams(window.location.search).get('review') === '90';
    // Check authentication
    const token = localStorage.getItem('token');
    if (!token) {
        window.location.href = 'login.html';
        return;
    }

    document.getElementById('today').textContent = new Date().toLocaleDateString('pt-BR', {
        weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'
    });

    // Set user info
    const user = JSON.parse(localStorage.getItem('user') || '{}');
    currentUser = user;
    document.getElementById('userInfo').textContent = `Olá, ${user.name}`;

    // Initialize theme
    initializeTheme();

    // Initialize closing day select
    initializeClosingDaySelect();

    // Initialize keep-alive (antes de carregar dados)
    keepAliveManager.start();

    // Load all data
    await loadAllData();

    // Check credit card resets
    if (!reviewOnly) await checkCreditCardResets();

    // Initialize event listeners
    initializeEventListeners();

    // Initialize charts
    initializeCharts();
    updateOverviewCharts();
    updateChartsTheme();
    if (reviewOnly) {
        navigateToPage('accounts');
        await hybridCenter.open();
        return;
    }
    bankPanel.check();
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && !document.querySelector('dialog[open], .modal.active')) bankPanel.check();
    });
}

function toggleTheme(event) {
    const root = document.documentElement;
    if (!document.startViewTransition || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        applyNextTheme();
        return;
    }
    if (root.classList.contains('theme-reveal')) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.style.setProperty('--theme-origin', x + 'px ' + y + 'px');
    root.style.setProperty('--theme-radius', Math.ceil(radius) + 'px');
    root.classList.add('theme-reveal');
    const transition = document.startViewTransition(applyNextTheme);
    transition.finished.finally(() => {
        root.classList.remove('theme-reveal');
        root.style.removeProperty('--theme-origin');
        root.style.removeProperty('--theme-radius');
    });
}

function applyNextTheme() {
    const body       = document.body;
    const current    = body.getAttribute('data-theme') || 'light';
    const next       = current === 'dark' ? 'light' : 'dark';
    const icon       = next === 'dark' ? fluxIcon('sun') : fluxIcon('moon');

    body.setAttribute('data-theme', next);
    localStorage.setItem('theme', next);

    const btn1 = document.getElementById('themeToggle');
    const btn2 = document.getElementById('themeToggleMobile');
    if (btn1) btn1.innerHTML = icon;
    if (btn2) btn2.innerHTML = icon;

    updateChartsTheme();
}

function initializeTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.body.setAttribute('data-theme', savedTheme);
    const icon = savedTheme === 'dark' ? fluxIcon('sun') : fluxIcon('moon');

    const btn1 = document.getElementById('themeToggle');
    const btn2 = document.getElementById('themeToggleMobile');
    if (btn1) { btn1.innerHTML = icon; btn1.addEventListener('click', toggleTheme); }
    if (btn2) { btn2.innerHTML = icon; btn2.addEventListener('click', toggleTheme); }
}


// =====================================================
// FUNÇÕES DE CARTÃO DE CRÉDITO
// =====================================================

// Inicializa o select de dias de fechamento (1-31)
function initializeClosingDaySelect() {
    const select = document.getElementById('accountClosingDay');
    if (!select) return;

    select.innerHTML = '';
    for (let day = 1; day <= 31; day++) {
        const option = document.createElement('option');
        option.value = day;
        option.textContent = `Dia ${day}`;
        select.appendChild(option);
    }
}

// Toggle campos de cartão de crédito no modal
function toggleCreditCardFields() {
    const accountType = document.getElementById('accountType').value;
    const creditCardFields = document.getElementById('creditCardFields');
    const balanceField = document.getElementById('balanceField');

    if (accountType === 'cartao') {
        creditCardFields.style.display = 'block';
        balanceField.style.display = 'none';
    } else {
        creditCardFields.style.display = 'none';
        balanceField.style.display = 'block';
    }
}

// Verifica e executa reset automático de cartões
async function checkCreditCardResets() {
    try {
        const response = await apiCall('/api/accounts/check-resets', {
            method: 'POST'
        });

        if (response && response.reset_cards && response.reset_cards.length > 0) {
            showCreditCardResetNotification(response.reset_cards);
            // Recarrega as contas para atualizar os saldos
            await loadAccounts();
        }
    } catch (error) {
        console.error('Erro ao verificar reset de cartões:', error);
    }
}

// Mostra notificação de reset de cartão
function showCreditCardResetNotification(resetCards) {
    const notification = document.getElementById('creditCardResetNotification');
    if (!notification) return;

    const cardNames = resetCards.map(card => card.name).join(', ');
    const text = resetCards.length === 1
        ? `O limite do cartão "${cardNames}" foi restaurado automaticamente!`
        : `Os limites dos cartões ${cardNames} foram restaurados automaticamente!`;

    notification.querySelector('.notification-text').textContent = text;
    notification.style.display = 'block';

    // Auto-hide após 10 segundos
    setTimeout(() => {
        closeCreditCardNotification();
    }, 10000);
}

// Fecha notificação de reset
function closeCreditCardNotification() {
    const notification = document.getElementById('creditCardResetNotification');
    if (notification) {
        notification.style.display = 'none';
    }
}

// Reset manual de cartão de crédito
async function resetCreditCard(accountId) {
    if (!confirm('Deseja restaurar o limite deste cartão de crédito para o valor total?')) {
        return;
    }

    try {
        const response = await apiCall(`/api/accounts/${accountId}/reset`, {
            method: 'POST'
        });

        if (response && response.card) {
            showNotification(`Limite do cartão "${response.card.name}" restaurado para R$ ${formatCurrency(response.card.credit_limit)}!`, 'success');
            await loadAccounts();
            updateOverview();
        }
    } catch (error) {
        console.error('Erro ao resetar cartão:', error);
        showNotification('Erro ao resetar limite do cartão', 'error');
    }
}

function daysToClosing(day, now = new Date()) {
    const year = now.getFullYear();
    const month = now.getMonth();
    const today = now.getDate();
    const last = new Date(year, month + 1, 0).getDate();
    const closing = Math.min(day, last);
    if (closing >= today) return closing - today;
    return last - today + Math.min(day, new Date(year, month + 2, 0).getDate());
}

// Exibe alertas de cartões próximos do fechamento
function displayCreditCardAlerts() {
    const alertsContainer = document.getElementById('creditCardAlerts');
    if (!alertsContainer) return;

    const creditCards = accounts.filter(a => a.type === 'cartao');
    const alerts = [];

    creditCards.forEach(card => {
        const closingDay = card.closing_day || 1;
        const daysUntilClosing = daysToClosing(closingDay);

        const usedLimit = (card.credit_limit || 0) - (card.balance || 0);
        const usagePercentage = card.credit_limit > 0 ? (usedLimit / card.credit_limit) * 100 : 0;

        // Alerta se fechamento próximo (3 dias ou menos)
        if (daysUntilClosing <= 3 && daysUntilClosing >= 0) {
            alerts.push({
                type: 'warning',
                icon: fluxIcon('calendar'),
                message: `Cartão "${card.name}" fecha em ${daysUntilClosing} dia(s)! Fatura: R$ ${formatCurrency(usedLimit)}`
            });
        }

        // Alerta se limite está alto (80% ou mais)
        if (usagePercentage >= 80) {
            alerts.push({
                type: usagePercentage >= 95 ? 'danger' : 'warning',
                icon: fluxIcon('card'),
                message: `Cartão "${card.name}" está com ${usagePercentage.toFixed(1)}% do limite utilizado!`
            });
        }
    });

    if (alerts.length > 0) {
        alertsContainer.style.display = 'block';
        alertsContainer.innerHTML = alerts.map(alert => `
            <div class="credit-card-alert ${alert.type}">
                <span class="alert-icon">${alert.icon}</span>
                <span class="alert-message">${escapeHtml(alert.message)}</span>
            </div>
        `).join('');
    } else {
        alertsContainer.style.display = 'none';
    }
}

function initializeEventListeners() {
    // Logout
    document.getElementById('logoutBtn').addEventListener('click', logout);

    // ── Sidebar collapse (desktop) ─────────────────────────────────────────
    initializeSidebarCollapse();

    // ── User avatar (initials) ─────────────────────────────────────────────
    initializeUserAvatar();

    // ── Category chart list/pie toggle ─────────────────────────────────────
    initializeCategoryViewToggle();

    // ── Evolução Mensal: alternância 6M / 12M ───────────────────────────────
    initializeTrendRangeToggle();
    initializeTrendViewToggle();

    // ── Botão "+ Novo lançamento" da topbar ──────────────────────────────────
    initializeQuickAddMenu();

    // ── Mobile navigation ──────────────────────────────────────────────────
    // Sidebar toggle (hamburger button in header)
    const menuToggle = document.getElementById('menuToggle');
    if (menuToggle) {
        menuToggle.addEventListener('click', toggleSidebar);
        window.matchMedia('(min-width: 1024px)').addEventListener('change', closeSidebar);
    }

    // Theme toggle (mobile header button mirrors sidebar button)
    const themeToggleMobile = document.getElementById('themeToggleMobile');
    if (themeToggleMobile) themeToggleMobile.addEventListener('click', toggleTheme);

    // Import CSV/Excel
    const importBtn = document.getElementById('importBtn');
    const importFile = document.getElementById('importFile');
    if (importBtn && importFile) {
        importBtn.addEventListener('click', () => {
            const select = document.getElementById('importAccountSelect');
            if (select && !select.value) {
                showNotification('Selecione a conta de destino antes de importar.', 'warning');
                return;
            }
            importFile.click();
        });
        importFile.addEventListener('change', handleImport);
    }

    // Bottom nav buttons
    document.querySelectorAll('.bottom-nav-item').forEach(btn => {
        btn.addEventListener('click', () => navigateToPage(btn.dataset.page));
    });

    // Close sidebar when clicking outside (overlay click already handled inline)
    const profile = document.getElementById('profileMenu');
    const dismissProfile = event => {
        if (profile.open && !profile.contains(event.target)) profile.open = false;
    };
    document.addEventListener('click', dismissProfile);
    document.addEventListener('focusin', dismissProfile);
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        if (profile.open) {
            profile.open = false;
            profile.querySelector('summary').focus();
        } else closeSidebar();
    });

    // Navigation (sidebar items)
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            const page = item.dataset.page;
            navigateToPage(page);
            closeSidebar(); // auto-close on mobile after navigation
        });
    });

    // Overview account selector
    const overviewSelectedAccount = document.getElementById('overviewSelectedAccount');
    if (overviewSelectedAccount) {
        overviewSelectedAccount.addEventListener('change', onOverviewAccountSelectionChanged);
    }

    // Income events
    document.getElementById('addIncomeBtn').addEventListener('click', () => openIncomeModal());
    document.getElementById('incomeForm').addEventListener('submit', saveIncome);
    document.getElementById('incomeMonthFilter').addEventListener('change', filterIncomes);
    document.getElementById('incomeAccountFilter').addEventListener('change', filterIncomes);
    document.getElementById('selectedAccount').addEventListener('change', onAccountSelectionChanged);

    // Expense events
    document.getElementById('addExpenseBtn').addEventListener('click', () => openExpenseModal());
    document.getElementById('expenseForm').addEventListener('submit', saveExpense);
    document.getElementById('expenseMonthFilter').addEventListener('change', filterExpenses);
    document.getElementById('expenseCategoryFilter').addEventListener('change', filterExpenses);
    document.getElementById('expenseOrigin')?.addEventListener('change', filterExpenses);
    document.getElementById('expenseAccountFilter').addEventListener('change', filterExpenses);
    document.getElementById('expenseSearchFilter').addEventListener('input', filterExpenses);
    document.getElementById('clearExpenseFilters').addEventListener('click', clearExpenseFilters);

    // Budget events
    document.getElementById('addBudgetBtn').addEventListener('click', () => openBudgetModal());
    document.getElementById('budgetForm').addEventListener('submit', saveBudget);
    document.getElementById('budgetMonthFilter').addEventListener('change', filterBudgets);

    // Account events
    document.getElementById('addAccountBtn').addEventListener('click', () => openAccountModal());
    document.getElementById('accountForm').addEventListener('submit', saveAccount);

    // Goal events — delegated to goals.js to avoid duplicate listeners
    if (typeof initializeGoalEventListeners === 'function') {
        initializeGoalEventListeners();
    }

    // Category events
    document.getElementById('addCategoryBtn').addEventListener('click', () => openCategoryModal());
    document.getElementById('categoryForm').addEventListener('submit', saveCategory);

    // Comparison
    document.getElementById('compareBtn').addEventListener('click', compareMonths);

    // Modal close
    document.querySelectorAll('.close').forEach(closeBtn => {
        closeBtn.addEventListener('click', () => {
            closeAllModals();
        });
    });

    // Close modal on outside click
    window.addEventListener('click', (event) => {
        if (event.target.classList.contains('modal')) {
            closeAllModals();
        }
    });
}

// Navigation
function navigateToPage(page) {
    // Update active sidebar nav item
    document.querySelectorAll('.nav-item').forEach(item => item.classList.remove('active'));
    const activeNav = document.querySelector(`.nav-item[data-page="${page}"]`);
    if (activeNav) activeNav.classList.add('active');

    // Update active bottom nav item
    document.querySelectorAll('.bottom-nav-item').forEach(btn => btn.classList.remove('active'));
    const activeBn = document.querySelector(`.bottom-nav-item[data-page="${page}"]`);
    if (activeBn) activeBn.classList.add('active');

    // Update active page
    const previousPage = document.querySelector('.page.active');
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    const pageEl = document.getElementById(`${page}-page`);
    if (pageEl) pageEl.classList.add('active');
    if (pageEl && pageEl !== previousPage) {
        pageEl.querySelectorAll('[data-money-counter]').forEach(node => {
            const state = moneyAnimations.get(node);
            if (state) animateMoney(node.id, state.target, true);
        });
    }

    // Update page title
    const titles = {
        'overview':   'Visão Geral',
        'incomes':    'Receitas',
        'expenses':   'Despesas',
        'budgets':    'Orçamentos',
        'accounts':   'Contas',
        'goals':      'Metas',
        'categories': 'Categorias',
        'reports':    'Relatórios'
    };
    document.getElementById('pageTitle').textContent = titles[page] || page;

    // Load page-specific data
    if (page === 'categories') displayCategories();
    if (page === 'accounts') bankPanel.load();
    if (page === 'goals') loadGoals();

    // Scroll page content to top on navigation
    const pageContent = document.querySelector('.page-content');
    if (pageContent) pageContent.scrollTop = 0;
}

// ── Mobile sidebar helpers ────────────────────────────────────────────────────
function toggleSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const overlay = document.getElementById('sidebarOverlay');
    const isOpen  = sidebar.classList.toggle('open');
    document.getElementById('menuToggle').setAttribute('aria-expanded', String(isOpen));
    if (overlay) overlay.classList.toggle('active', isOpen);
    document.body.style.overflow = isOpen ? 'hidden' : '';
}

function closeSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const overlay = document.getElementById('sidebarOverlay');
    sidebar.classList.remove('open');
    document.getElementById('menuToggle').setAttribute('aria-expanded', 'false');
    if (overlay) overlay.classList.remove('active');
    document.body.style.overflow = '';
}

// ── Sidebar collapse (desktop "recolher para ícones") ──────────────────────
function initializeSidebarCollapse() {
    const app = document.getElementById('app');
    const collapseBtn = document.getElementById('sidebarCollapseBtn');
    const expandBtn = document.getElementById('sidebarExpandBtn');
    if (!app || !collapseBtn) return;

    if (localStorage.getItem('sidebarCollapsed') === 'true') {
        app.classList.add('sidebar-collapsed');
    }

    const toggleCollapse = () => {
        const collapsed = app.classList.toggle('sidebar-collapsed');
        localStorage.setItem('sidebarCollapsed', collapsed);
    };

    collapseBtn.addEventListener('click', toggleCollapse);
    if (expandBtn) expandBtn.addEventListener('click', toggleCollapse);
}

// ── Avatar com iniciais do usuário ──────────────────────────────────────────
function initializeUserAvatar() {
    const avatar = document.getElementById('userAvatar');
    if (!avatar) return;
    const name = (currentUser && currentUser.name) ? String(currentUser.name).trim() : '';
    const initials = name
        ? name.split(/\s+/).slice(0, 2).map(w => w[0]).join('').toUpperCase()
        : 'U';
    avatar.textContent = initials;
}

// ── Toggle lista/pizza — "Gastos por Categoria" ─────────────────────────────
function initializeCategoryViewToggle() {
    const pieBtn = document.getElementById('catViewPieBtn');
    const listBtn = document.getElementById('catViewListBtn');
    const canvas = document.getElementById('categoryRing');
    const listView = document.getElementById('categoryListView');
    if (!pieBtn || !listBtn || !canvas || !listView) return;

    pieBtn.addEventListener('click', () => {
        pieBtn.classList.add('active');
        listBtn.classList.remove('active');
        listView.style.display = 'none';
        canvas.style.display = 'grid';
        charts.categoryPie?.resize();
    });

    listBtn.addEventListener('click', () => {
        listBtn.classList.add('active');
        pieBtn.classList.remove('active');
        canvas.style.display = 'none';
        listView.style.display = 'flex';
        renderCategoryListView();
    });
}

// Lê os dados já calculados do gráfico de pizza (charts.categoryPie) e
// renderiza a mesma informação em formato de lista com barras de proporção.
function renderCategoryListView() {
    const listView = document.getElementById('categoryListView');
    if (!listView || !charts.categoryPie) return;

    const { labels, datasets } = charts.categoryPie.data;
    const values = (datasets && datasets[0] && datasets[0].data) || [];
    const colors = (datasets && datasets[0] && datasets[0].backgroundColor) || [];

    if (!labels || labels.length === 0) {
        listView.innerHTML = '<div class="category-list-empty">Nenhum gasto registrado neste mês.</div>';
        return;
    }

    const total = values.reduce((sum, v) => sum + (v || 0), 0) || 1;

    listView.innerHTML = labels.map((label, i) => {
        const value = values[i] || 0;
        const pct = value / total * 100;
        const color = colors[i] || 'var(--accent)';
        return `
            <div class="category-list-row">
                <span class="cat-dot" style="background:${color}"></span>
                <div class="cat-list-info">
                    <div class="cat-list-top">
                        <span>${escapeHtml(label)}</span>
                        <span>R$ ${formatCurrency(value)} · ${escapeHtml(shareText(value,total))}</span>
                    </div>
                    <div class="cat-bar-track">
                        <div class="cat-bar-fill" style="width:${pct}%;background:${color}"></div>
                    </div>
                </div>
            </div>`;
    }).join('');
}

// ── Evolução Mensal: alternância 6M / 12M ───────────────────────────────────
function initializeTrendRangeToggle() {
    const btn6 = document.getElementById('trendRange6m');
    const btn12 = document.getElementById('trendRange12m');
    if (!btn6 || !btn12) return;

    const setRange = (months, activeBtn, inactiveBtn) => {
        trendChartMonths = months;
        activeBtn.classList.add('active');
        inactiveBtn.classList.remove('active');
        updateMonthlyTrendChart();
    };

    btn6.addEventListener('click', () => setRange(6, btn6, btn12));
    btn12.addEventListener('click', () => setRange(12, btn12, btn6));
}

// ── Evolução Mensal: alternância barras / linha ─────────────────────────────
function initializeTrendViewToggle() {
    const barBtn = document.getElementById('trendViewBar');
    const lineBtn = document.getElementById('trendViewLine');
    if (!barBtn || !lineBtn) return;

    const setType = (type, activeBtn, inactiveBtn) => {
        if (trendChartType === type) return;
        trendChartType = type;
        activeBtn.classList.add('active');
        inactiveBtn.classList.remove('active');

        // Chart.js não troca bem o "type" de barra <-> linha em um chart já existente,
        // então recriamos o gráfico e repopulamos com os dados atuais.
        if (charts.monthlyTrend) {
            charts.monthlyTrend.destroy();
            charts.monthlyTrend = null;
        }
        try {
            createMonthlyTrendChart();
            updateChartsTheme();
            updateMonthlyTrendChart();
        } catch (e) {
            console.error('Erro ao trocar o tipo do gráfico Evolução Mensal:', e);
        }
    };

    barBtn.addEventListener('click', () => setType('bar', barBtn, lineBtn));
    lineBtn.addEventListener('click', () => setType('line', lineBtn, barBtn));
}

// ── Botão "+ Novo lançamento" da topbar (reaproveita os modais já existentes) ─
function initializeQuickAddMenu() {
    const btn = document.getElementById('quickAddBtn');
    const menu = document.getElementById('quickAddMenu');
    const incomeOption = document.getElementById('quickAddIncome');
    const expenseOption = document.getElementById('quickAddExpense');
    if (!btn || !menu) return;

    const closeMenu = () => { menu.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); };
    const toggleMenu = (e) => {
        e.stopPropagation();
        const isOpen = menu.classList.toggle('open');
        btn.setAttribute('aria-expanded', String(isOpen));
    };

    btn.addEventListener('click', toggleMenu);
    document.addEventListener('click', (e) => {
        if (!menu.contains(e.target) && e.target !== btn) closeMenu();
    });

    if (incomeOption) incomeOption.addEventListener('click', () => { closeMenu(); openIncomeModal(); });
    if (expenseOption) expenseOption.addEventListener('click', () => { closeMenu(); openExpenseModal(); });
}


// API Functions
// Controla se já tentamos renovar o token nesta sessão (evita loop)
let _tokenRefreshInProgress = false;

async function apiCall(endpoint, options = {}) {
    const token = localStorage.getItem('token');

    const config = {
        headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${token}`
        },
        ...options
    };

    try {
        const response = await fetch(`${API_BASE}${endpoint}`, config);

        if (response.status === 401) {
            // Tenta renovar o token silenciosamente antes de deslogar
            if (!_tokenRefreshInProgress && endpoint !== '/api/auth/refresh') {
                _tokenRefreshInProgress = true;
                try {
                    const refreshResp = await fetch(`${API_BASE}/api/auth/refresh`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${token}`
                        }
                    });
                    if (refreshResp.ok) {
                        const refreshData = await refreshResp.json();
                        localStorage.setItem('token', refreshData.token);
                        _tokenRefreshInProgress = false;
                        // Retenta a requisição original com o novo token
                        return apiCall(endpoint, options);
                    }
                } catch (_) {}
                _tokenRefreshInProgress = false;
            }
            // Refresh falhou — redireciona para login
            localStorage.removeItem('token');
            localStorage.removeItem('user');
            window.location.href = '/login.html';
            return;
        }

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.message || 'Erro na requisição');
        }

        return data;
    } catch (error) {
        console.error('API Error:', error);
        throw error;
    }
}

// Load Data Functions
async function loadAllData() {
    try {
        await Promise.all([
            loadCategories(),
            loadTransactions(),
            loadIncomes(),
            loadBudgets(),
            loadAccounts(),
            loadGoals(),
            loadTransfers()
        ]);

        // FORÇAR ATUALIZAÇÃO DE TODAS AS LISTAS APÓS CARREGAR TODOS OS DADOS
        await updateAllDisplays();
    } catch (error) {
        console.error('Erro ao carregar dados:', error);
    }
}

async function updateAllDisplays() {
    // Aguardar um pequeno delay para garantir que todos os dados foram processados
    await new Promise(resolve => setTimeout(resolve, 100));

    // Diagnóstico - verificar se os dados foram carregados
    console.log('🔄 Atualizando displays...', {
        transactions: transactions.length,
        categories: categories.length,
        accounts: accounts.length,
        budgets: budgets.length
    });

    // Atualizar todas as displays na ordem correta
    displayExpenses();
    displayIncomes();
    displayBudgets();
    displayAccounts();
    filterGoals();

    // Atualizar todos os seletores e resumos
    updateCategorySelects();
    updateAccountSelects();
    updateIncomeAccountSelects();
    updateOverviewAccountSelect();
    updateAccountSummary();
    updateOverviewAccountSummary();
    updateOverview();

    // Exibir alertas de cartões de crédito
    displayCreditCardAlerts();

    console.log('✅ Displays atualizados com sucesso');
}

// Função de debug para verificar se os dados estão sendo carregados
function debugDataLoading() {
    console.log('🔍 Estado dos dados:', {
        'Transações': transactions.length,
        'Categorias': categories.length,
        'Contas': accounts.length,
        'Orçamentos': budgets.length,
        'Receitas': incomes.length,
        'Metas': goals.length
    });
}

async function loadCategories() {
    try {
        const data = await apiCall('/api/categories');
        categories = data.categories || [];
        updateCategorySelects();
    } catch (error) {
        console.error('Erro ao carregar categorias:', error);
    }
}

async function loadTransactions() {
    try {
        const data = await apiCall('/api/transactions');
        transactions = data.transactions || [];
        // Remover displayExpenses() aqui - será chamado após todos os dados carregarem
    } catch (error) {
        console.error('Erro ao carregar transações:', error);
    }
}

async function loadIncomes() {
    try {
        const data = await apiCall('/api/incomes');
        incomes = data.incomes || [];

        // Popular selects de conta
        updateIncomeAccountSelects();

        displayIncomes();
        updateAccountSummary(); // Atualiza resumo se houver conta selecionada
    } catch (error) {
        console.error('Erro ao carregar receitas:', error);
    }
}

// Atualizar selects de conta na página de receitas
function updateIncomeAccountSelects() {
    const selects = ['incomeAccountFilter', 'selectedAccount'];

    selects.forEach(selectId => {
        const select = document.getElementById(selectId);
        if (!select) return;

        // Manter valor atual
        const currentValue = select.value;

        // Limpar opções (exceto a primeira)
        while (select.children.length > 1) {
            select.removeChild(select.lastChild);
        }

        // Adicionar contas disponíveis
        accounts.forEach(account => {
            const option = document.createElement('option');
            option.value = account._id;
            option.textContent = account.name;
            select.appendChild(option);
        });

        // Restaurar valor selecionado
        select.value = currentValue;
    });
}

async function loadBudgets() {
    try {
        const data = await apiCall('/api/budgets');
        budgets = data.budgets || [];
        displayBudgets();
    } catch (error) {
        console.error('Erro ao carregar orçamentos:', error);
    }
}

async function loadAccounts() {
    try {
        const data = await apiCall('/api/accounts');
        accounts = data.accounts || [];
        // O saldo retornado pelo backend já é o correto (inclui receitas, despesas e transferências)
        // NÃO recalcular no frontend para evitar sobrescrever valores corretos
        updateAccountSelects();
        updateIncomeAccountSelects(); // Popular selects específicos de receitas
        updateOverviewAccountSelect(); // Popular select da overview
        displayAccounts();
        updateAccountSummary(); // Atualizar resumo se houver conta selecionada
        updateOverviewAccountSummary(); // Atualizar resumo da overview
        displayCreditCardAlerts(); // Atualizar alertas de cartões
    } catch (error) {
        console.error('Erro ao carregar contas:', error);
    }
}

// Função para recalcular todos os saldos das contas no backend
async function recalculateAllBalances() {
    try {
        // 1. Chamar a API para forçar o recálculo no servidor
        await apiCall('/api/accounts/recalculate', { method: 'POST' });

        // 2. Buscar dados atualizados do servidor
        await Promise.all([loadAccounts(), loadTransfers(), loadTransactions(), loadIncomes()]);

        updateOverview();
        showNotification('Saldos das contas atualizados!', 'success');
    } catch (error) {
        console.error('Erro ao recalcular saldos:', error);
        showNotification('Erro ao atualizar saldos', 'error');
    }
}

function cashBalance(accounts) {
    return accounts.reduce((total, account) =>
        account.type === 'cartao' ? total : total + Number(account.balance || 0), 0);
}

// Update Selects
function updateCategorySelects() {
    const selects = ['expenseCategory', 'budgetCategory', 'expenseCategoryFilter'];

    selects.forEach(selectId => {
        const select = document.getElementById(selectId);
        if (select) {
            const currentValue = select.value;
            select.innerHTML = selectId.includes('Filter') ?
                '<option value="">Todas as categorias</option>' :
                '<option value="">Selecione uma categoria</option>';

            categories.forEach(category => {
                const option = new Option(category.name, category._id);
                select.add(option);
            });

            if (currentValue) select.value = currentValue;
        }
    });
}

function updateAccountSelects() {
    const selects = ['incomeAccount', 'expenseAccount', 'incomeAccountFilter', 'expenseAccountFilter', 'importAccountSelect'];

    selects.forEach(selectId => {
        const select = document.getElementById(selectId);
        if (select) {
            const currentValue = select.value;
            select.innerHTML = selectId.includes('Filter') ?
                '<option value="">Todas as contas</option>' :
                selectId === 'importAccountSelect' ?
                '<option value="">Conta para importação...</option>' :
                '<option value="">Selecione uma conta</option>';

            accounts.forEach(account => {
                const option = new Option(account.name, account._id);
                select.add(option);
            });

            if (currentValue) select.value = currentValue;
        }
    });
}

// Overview Functions
function updateOverview() {
    const currentMonth = todayLocalISODate().slice(0, 7);

    // Calculate totals
    const monthIncomes = incomes.filter(i => i.month === currentMonth);
    const monthExpenses = transactions.filter(t => t.month === currentMonth);

    const totalIncome = monthIncomes.reduce((sum, i) => sum + (i.amount || 0), 0);
    const totalExpense = monthExpenses.reduce((sum, t) => sum + (t.expense || 0), 0);
    const totalBalance = cashBalance(accounts);
    const monthSavings = totalIncome - totalExpense;

    // Update UI
    animateMoney('totalBalance', totalBalance);
    animateMoney('monthIncome', totalIncome);
    animateMoney('monthExpense', totalExpense);
    animateMoney('monthSavings', monthSavings);

    // Color savings based on positive/negative
    const savingsElement = document.getElementById('monthSavings');
    savingsElement.style.color = monthSavings >= 0 ? 'var(--success)' : 'var(--danger)';

    // Comparação com o mês anterior (dados reais já carregados, sem novas chamadas à API)
    try { updateKPIDeltas(totalIncome, totalExpense, monthSavings, currentMonth); }
    catch (e) { console.error('Erro ao calcular variação dos KPIs:', e); }

    // Display recent transactions
    try { displayRecentTransactions(); }
    catch (e) { console.error('Erro ao exibir transações recentes:', e); }

    // Update charts
    updateOverviewCharts();
}

// Calcula e exibe a variação percentual dos KPIs em relação ao mês anterior
function updateKPIDeltas(currentIncome, currentExpense, currentSavings, currentMonth) {
    const [year, month] = currentMonth.split('-').map(Number);
    const prevDate = new Date(year, month - 2, 1); // month é 1-indexado no currentMonth
    const prevMonth = `${prevDate.getFullYear()}-${String(prevDate.getMonth() + 1).padStart(2, '0')}`;

    const prevIncome = incomes.filter(i => i.month === prevMonth).reduce((s, i) => s + (i.amount || 0), 0);
    const prevExpense = transactions.filter(t => t.month === prevMonth).reduce((s, t) => s + (t.expense || 0), 0);
    const prevSavings = prevIncome - prevExpense;

    renderStatDelta('monthIncomeDelta', currentIncome, prevIncome, true);
    renderStatDelta('monthExpenseDelta', currentExpense, prevExpense, false);
    renderStatDelta('monthSavingsDelta', currentSavings, prevSavings, true);
}

// higherIsBetter: true para receitas/economia (subir é bom), false para despesas (subir é ruim)
function renderStatDelta(elementId, current, previous, higherIsBetter) {
    const el = document.getElementById(elementId);
    if (!el) return;

    if (!previous) {
        el.textContent = '';
        el.className = 'stat-delta';
        return;
    }

    const change = ((current - previous) / Math.abs(previous)) * 100;
    const isUp = change >= 0;
    const isGood = higherIsBetter ? isUp : !isUp;
    const arrow = isUp ? '▲' : '▼';

    el.textContent = `${arrow} ${Math.abs(change).toFixed(1)}% vs mês anterior`;
    el.className = `stat-delta ${isGood ? 'up' : 'down'}`;
}

// Ícones por categoria/fonte, para dar identidade visual às transações (igual à demonstração)
const CATEGORY_ICON_MAP = {
    'mercado': fluxIcon('cart'), 'supermercado': fluxIcon('cart'), 'compras': fluxIcon('cart'),
    'alimentação': fluxIcon('food'), 'alimentacao': fluxIcon('food'), 'restaurante': fluxIcon('food'), 'padaria': fluxIcon('food'),
    'transporte': fluxIcon('car'), 'combustível': fluxIcon('car'), 'combustivel': fluxIcon('car'), 'uber': fluxIcon('car'), '99': fluxIcon('car'),
    'contas': fluxIcon('bill'), 'água': fluxIcon('bill'), 'agua': fluxIcon('bill'), 'energia': fluxIcon('bill'), 'luz': fluxIcon('bill'), 'internet': fluxIcon('bill'), 'telefone': fluxIcon('bill'),
    'moradia': fluxIcon('home'), 'aluguel': fluxIcon('home'), 'condomínio': fluxIcon('home'), 'condominio': fluxIcon('home'),
    'saúde': fluxIcon('health'), 'saude': fluxIcon('health'), 'farmácia': fluxIcon('health'), 'farmacia': fluxIcon('health'),
    'educação': fluxIcon('book'), 'educacao': fluxIcon('book'), 'curso': fluxIcon('book'),
    'lazer': fluxIcon('play'), 'viagem': fluxIcon('play'), 'assinatura': fluxIcon('play'), 'streaming': fluxIcon('play'),
    'investimento': fluxIcon('trend'), 'presente': fluxIcon('tag'), 'pet': fluxIcon('tag'), 'roupa': fluxIcon('shirt'), 'vestuário': fluxIcon('shirt'), 'outros': fluxIcon('grid'),
    'beleza': fluxIcon('tag'), 'seguro': fluxIcon('tag'), 'imposto': fluxIcon('bill')
};

function getCategoryIcon(text, fallback = fluxIcon('tag')) {
    const key = (text || '').toLowerCase();
    for (const term in CATEGORY_ICON_MAP) {
        if (key.includes(term)) return CATEGORY_ICON_MAP[term];
    }
    return fallback;
}

function getTransactionIcon(text, isIncome) {
    const key = (text || '').toLowerCase();
    const matched = getCategoryIcon(key, null);
    if (matched) return matched;
    if (isIncome) {
        if (key.includes('salário') || key.includes('salario')) return fluxIcon('work');
        if (key.includes('freela')) return fluxIcon('work');
        return fluxIcon('income');
    }
    return fluxIcon('expense');
}

function displayRecentTransactions() {
    const container = document.getElementById('recentTransactions');
    const recent = [...transactions, ...incomes.map(i => ({...i, isIncome: true}))]
        .sort((a, b) => new Date(b.date || b.created_at) - new Date(a.date || a.created_at))
        .slice(0, 5);

    if (recent.length === 0) {
        container.innerHTML = '<div class="category-list-empty">Nenhuma transação registrada ainda.</div>';
        return;
    }

    container.innerHTML = recent.map(item => {
        const isIncome = item.isIncome;
        const amount = isIncome ? item.amount : item.expense;
        const description = isIncome ? item.source : item.reason;
        const amountClass = isIncome ? 'income' : 'expense';
        const sign = isIncome ? '+' : '-';

        let subtitle = item.date ? formatDate(item.date) : formatMonth(item.month);
        let categoryIcon;
        if (!isIncome && item.category_id) {
            const category = categories.find(c => c._id === item.category_id);
            if (category) {
                categoryIcon = categorySymbol(category);
                subtitle = `${category.name} · ${subtitle}`;
            }
        }

        const icon = categoryIcon || getTransactionIcon(description, isIncome);

        return `
            <div class="transaction-item">
                <div class="transaction-info">
                    <div class="transaction-icon ${amountClass}">${icon}</div>
                    <div class="transaction-details">
                        <h4>${escapeHtml(description)}</h4>
                        <p>${escapeHtml(subtitle)}</p>
                    </div>
                </div>
                <div class="transaction-amount ${amountClass}">
                    ${sign} R$ ${formatCurrency(amount)}
                </div>
            </div>
        `;
    }).join('');
}

// Income Functions
// Event handler para mudança na seleção de conta
function onAccountSelectionChanged() {
    const selectedAccountId = document.getElementById('selectedAccount').value;

    // Atualizar o filtro de conta também
    const incomeAccountFilter = document.getElementById('incomeAccountFilter');
    if (selectedAccountId) {
        incomeAccountFilter.value = selectedAccountId;
    }

    // Atualizar resumo e filtros
    updateAccountSummary();
    filterIncomes();
}

// Atualizar resumo da conta selecionada
function updateAccountSummary() {
    const selectedAccountId = document.getElementById('selectedAccount').value;
    const summaryContainer = document.getElementById('accountSummary');

    if (!selectedAccountId) {
        summaryContainer.style.display = 'none';
        return;
    }

    const selectedAccount = accounts.find(a => a._id === selectedAccountId);
    if (!selectedAccount) {
        summaryContainer.style.display = 'none';
        return;
    }

    // Filtrar receitas da conta selecionada
    const accountIncomes = incomes.filter(income => income.account_id === selectedAccountId);

    // Calcular estatísticas
    const totalIncomes = accountIncomes.reduce((sum, income) => sum + income.amount, 0);

    // Mês atual (YYYY-MM)
    const currentDate = new Date();
    const currentMonth = `${currentDate.getFullYear()}-${String(currentDate.getMonth() + 1).padStart(2, '0')}`;
    const currentMonthIncomes = accountIncomes
        .filter(income => income.month === currentMonth)
        .reduce((sum, income) => sum + income.amount, 0);

    // Maior receita
    const largestIncome = accountIncomes.length > 0
        ? Math.max(...accountIncomes.map(income => income.amount))
        : 0;

    // Última receita (mais recente)
    const sortedIncomes = [...accountIncomes].sort((a, b) => {
        if (a.month === b.month) return 0;
        return a.month > b.month ? -1 : 1;
    });
    const lastIncome = sortedIncomes.length > 0 ? sortedIncomes[0] : null;

    // Atualizar elementos do resumo
    document.getElementById('summaryAccountName').textContent = selectedAccount.name;
    document.getElementById('summaryAccountType').textContent = getAccountTypeLabel(selectedAccount.type);
    animateMoney('summaryTotalIncomes', totalIncomes);
    animateMoney('summaryCurrentMonth', currentMonthIncomes);
    animateMoney('summaryLargestIncome', largestIncome);
    document.getElementById('summaryLastIncome').textContent = lastIncome
        ? `${formatMonth(lastIncome.month)} - R$ ${formatCurrency(lastIncome.amount)}`
        : '-';

    // Mostrar resumo
    summaryContainer.style.display = 'block';
}

// Helper para obter label do tipo de conta
function getAccountTypeLabel(type) {
    const typeLabels = {
        'corrente': 'Conta Corrente',
        'poupanca': 'Poupança',
        'cartao': 'Cartão de Crédito',
        'investimento': 'Investimento'
    };
    return typeLabels[type] || type;
}

// Overview Account Functions
function onOverviewAccountSelectionChanged() {
    updateOverviewAccountSummary();
    updateOverview(); // Recalcular estatísticas gerais se necessário
}

function updateOverviewAccountSummary() {
    const selectedAccountId = document.getElementById('overviewSelectedAccount').value;
    const summaryContainer = document.getElementById('overviewAccountSummary');

    if (!selectedAccountId) {
        summaryContainer.style.display = 'none';
        return;
    }

    const selectedAccount = accounts.find(a => a._id === selectedAccountId);
    if (!selectedAccount) {
        summaryContainer.style.display = 'none';
        return;
    }

    // Filtrar receitas e transações da conta selecionada
    const accountIncomes = incomes.filter(income => income.account_id === selectedAccountId);
    const accountTransactions = transactions.filter(t => t.account_id === selectedAccountId);

    // Calcular estatísticas
    const currentDate = new Date();
    const currentMonth = `${currentDate.getFullYear()}-${String(currentDate.getMonth() + 1).padStart(2, '0')}`;

    // Receitas do mês atual
    const monthIncomes = accountIncomes
        .filter(income => income.month === currentMonth)
        .reduce((sum, income) => sum + income.amount, 0);

    // Despesas do mês atual (transações com expense > 0)
    const monthExpenses = accountTransactions
        .filter(t => t.month === currentMonth && t.expense > 0)
        .reduce((sum, t) => sum + t.expense, 0);

    // Balanço do mês (receitas - despesas)
    const monthBalance = monthIncomes - monthExpenses;

    // Atualizar elementos do resumo
    document.getElementById('overviewSummaryAccountName').textContent = selectedAccount.name;
    document.getElementById('overviewSummaryAccountType').textContent = getAccountTypeLabel(selectedAccount.type);
    animateMoney('overviewAccountBalance', selectedAccount.balance || 0);
    animateMoney('overviewAccountIncomes', monthIncomes);
    animateMoney('overviewAccountExpenses', monthExpenses);
    animateMoney('overviewMonthBalance', monthBalance);

    // Mostrar resumo
    summaryContainer.style.display = 'block';
}

// Popular select de conta na overview
function updateOverviewAccountSelect() {
    const select = document.getElementById('overviewSelectedAccount');
    if (!select) return;

    // Manter valor atual
    const currentValue = select.value;

    // Limpar opções (exceto a primeira)
    while (select.children.length > 1) {
        select.removeChild(select.lastChild);
    }

    // Adicionar contas disponíveis
    accounts.forEach(account => {
        const option = document.createElement('option');
        option.value = account._id;
        option.textContent = account.name;
        select.appendChild(option);
    });

    // Restaurar valor selecionado
    select.value = currentValue;
}

function displayIncomes(filtered = incomes) {
    const tbody = document.querySelector('#incomesTable tbody');

    // Se há conta selecionada, destacar apenas suas receitas
    const selectedAccountId = document.getElementById('selectedAccount').value;
    let displayIncomes = filtered;

    if (selectedAccountId) {
        displayIncomes = filtered.filter(income => income.account_id === selectedAccountId);
    }

    displayIncomes = [...displayIncomes].sort((a, b) => {
        const dateA = a.date ? `${a.date}` : `${a.month}-01`;
        const dateB = b.date ? `${b.date}` : `${b.month}-01`;
        return dateB.localeCompare(dateA) || new Date(b.created_at) - new Date(a.created_at);
    });

    tbody.innerHTML = displayIncomes.map(income => {
        const account = accounts.find(a => a._id === income.account_id);
        const accountName = account ? account.name : '-';
        const isSelectedAccount = income.account_id === selectedAccountId;
        const rowClass = isSelectedAccount ? 'selected-account-income' : '';

        return `
            <tr class="${rowClass}">
                <td data-label="Mês">${formatMonth(income.month)}</td>
                <td data-label="Data">${formatDate(income.date)}</td>
                <td data-label="Fonte">${escapeHtml(income.source)}</td>
                <td data-label="Valor">R$ ${formatCurrency(income.amount)}</td>
                <td data-label="Conta">${escapeHtml(accountName)}</td>
                <td data-label="Ações" style="gap:.5rem;flex-wrap:wrap;">
                    <button onclick="editIncome('${income._id}')" class="btn-secondary btn-sm">Editar</button>
                    <button onclick="deleteIncome('${income._id}')" class="btn-danger btn-sm">Excluir</button>
                </td>
            </tr>
        `;
    }).join('');
}

function filterIncomes() {
    const monthFilter = document.getElementById('incomeMonthFilter').value;
    const accountFilter = document.getElementById('incomeAccountFilter').value;
    const selectedAccount = document.getElementById('selectedAccount').value;

    let filtered = incomes.filter(income => {
        const matchesMonth = !monthFilter || income.month === monthFilter;
        const matchesAccount = !accountFilter || income.account_id === accountFilter;

        // Se há conta selecionada, dar prioridade a ela
        if (selectedAccount) {
            return matchesMonth && income.account_id === selectedAccount;
        }

        return matchesMonth && matchesAccount;
    });

    displayIncomes(filtered);
}

function openIncomeModal(income = null) {
    const modal = document.getElementById('incomeModal');
    const form = document.getElementById('incomeForm');

    form.reset();

    if (income) {
        document.getElementById('incomeModalTitle').textContent = 'Editar Receita';
        document.getElementById('incomeId').value = income._id;
        document.getElementById('incomeMonth').value = income.month;
        document.getElementById('incomeDate').value = income.date || '';
        document.getElementById('incomeSource').value = income.source;
        document.getElementById('incomeAmount').value = income.amount;
        document.getElementById('incomeAccount').value = income.account_id || '';
    } else {
        document.getElementById('incomeModalTitle').textContent = 'Nova Receita';
        const now = new Date();
        document.getElementById('incomeMonth').value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
        document.getElementById('incomeDate').value = todayLocalISODate();
    }

    modal.style.display = 'block';
}

function closeIncomeModal() {
    document.getElementById('incomeModal').style.display = 'none';
}

async function saveIncome(event) {
    event.preventDefault();

    const incomeId = document.getElementById('incomeId').value;
    const incomeData = {
        month: document.getElementById('incomeMonth').value,
        date: document.getElementById('incomeDate').value || null,
        source: document.getElementById('incomeSource').value,
        amount: parseFloat(document.getElementById('incomeAmount').value),
        account_id: document.getElementById('incomeAccount').value || null
    };

    try {
        if (incomeId) {
            await apiCall(`/api/incomes/${incomeId}`, {
                method: 'PUT',
                body: JSON.stringify(incomeData)
            });
        } else {
            await apiCall('/api/incomes', {
                method: 'POST',
                body: JSON.stringify(incomeData)
            });
        }

        closeIncomeModal();
        await loadIncomes();
        await loadAccounts(); // Recarrega as contas para atualizar os saldos
        updateOverview();
        showNotification('Receita salva com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao salvar receita:', error);
        showNotification('Erro ao salvar receita', 'error');
    }
}

function editIncome(incomeId) {
    const income = incomes.find(i => i._id === incomeId);
    if (income) {
        openIncomeModal(income);
    }
}

async function deleteIncome(incomeId) {
    if (!confirm('Tem certeza que deseja excluir esta receita?')) {
        return;
    }

    try {
        await apiCall(`/api/incomes/${incomeId}`, {
            method: 'DELETE'
        });

        await loadIncomes();
        await loadAccounts(); // Recarrega as contas para atualizar os saldos
        updateOverview();
        showNotification('Receita excluída com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao excluir receita:', error);
        showNotification('Erro ao excluir receita', 'error');
    }
}

// Expense Functions
function displayExpenses(filtered = transactions) {
    const tbody = document.querySelector('#expensesTable tbody');

    // Aguardar um pouco se os dados ainda não estiverem carregados
    if (categories.length === 0 || accounts.length === 0) {
        console.log('⏳ Aguardando carregamento de dados para exibir despesas...');
        setTimeout(() => displayExpenses(filtered), 200);
        return;
    }

    const sorted = [...filtered].sort((a, b) => {
        const dateA = a.date ? `${a.date}` : `${a.month}-01`;
        const dateB = b.date ? `${b.date}` : `${b.month}-01`;
        return dateB.localeCompare(dateA) || new Date(b.created_at) - new Date(a.created_at);
    });

    tbody.innerHTML = sorted.map(transaction => {
        const category = categories.find(c => c._id === transaction.category_id);
        const account = accounts.find(a => a._id === transaction.account_id);
        const categoryName = category ? category.name : (transaction.reason?.startsWith('Transferência:') ? 'Transferência' : 'Sem categoria');
        const accountName = account ? account.name : '-';

        return `
            <tr>
                <td data-label="Mês">${formatMonth(transaction.month)}</td>
                <td data-label="Data">${formatDate(transaction.date)}</td>
                <td data-label="Motivo">${escapeHtml(transaction.reason)}${transaction.bank_ref ? '<br><small>Meu Pluggy</small>' : ''}</td>
                <td data-label="Valor">R$ ${formatCurrency(transaction.expense || 0)}</td>
                <td data-label="Categoria">${escapeHtml(categoryName)}</td>
                <td data-label="Conta">${escapeHtml(accountName)}</td>
                <td data-label="Ações" style="gap:.5rem;flex-wrap:wrap;">
                    <button onclick="editExpense('${transaction._id}')" class="btn-secondary btn-sm">Editar</button>
                    <button onclick="deleteExpense('${transaction._id}')" class="btn-danger btn-sm">Excluir</button>
                </td>
            </tr>
        `;
    }).join('');
}

function filterExpenses() {
    const monthFilter = document.getElementById('expenseMonthFilter').value;
    const categoryFilter = document.getElementById('expenseCategoryFilter').value;
    const accountFilter = document.getElementById('expenseAccountFilter').value;
    const searchFilter = document.getElementById('expenseSearchFilter').value.toLowerCase();
    const origin = document.getElementById('expenseOrigin')?.value;
    const defined = new Set(categories.filter(c => c.name.trim().toLowerCase() !== 'outros').map(c => c._id));

    let filtered = transactions.filter(transaction => {
        if (origin === 'manual' && transaction.bank_ref) return false;
        if (origin === 'bank' && !transaction.bank_ref) return false;
        if (origin === 'review' && (!transaction.bank_ref || defined.has(transaction.category_id))) return false;
        const matchesMonth = !monthFilter || transaction.month === monthFilter;
        const matchesCategory = !categoryFilter || transaction.category_id === categoryFilter;
        const matchesAccount = !accountFilter || transaction.account_id === accountFilter;
        const matchesSearch = !searchFilter || transaction.reason.toLowerCase().includes(searchFilter);
        return matchesMonth && matchesCategory && matchesAccount && matchesSearch;
    });

    displayExpenses(filtered);
    updateExpenseFilterCount(filtered.length, transactions.length);
}

function clearExpenseFilters() {
    document.getElementById('expenseOrigin').value = '';
    document.getElementById('expenseMonthFilter').value = '';
    document.getElementById('expenseCategoryFilter').value = '';
    document.getElementById('expenseAccountFilter').value = '';
    document.getElementById('expenseSearchFilter').value = '';
    filterExpenses();
}

function updateExpenseFilterCount(filtered, total) {
    const countElement = document.getElementById('expenseFilterCount');
    if (filtered === total) {
        countElement.textContent = `${total} despesas`;
    } else {
        countElement.textContent = `${filtered} de ${total} despesas`;
    }
}

function openExpenseModal(expense = null) {
    const modal = document.getElementById('expenseModal');
    const form = document.getElementById('expenseForm');

    form.reset();

    if (expense) {
        document.getElementById('expenseModalTitle').textContent = 'Editar Despesa';
        document.getElementById('expenseId').value = expense._id;
        document.getElementById('expenseMonth').value = expense.month;
        document.getElementById('expenseDate').value = expense.date || '';
        document.getElementById('expenseReason').value = expense.reason;
        document.getElementById('expenseAmount').value = expense.expense;
        document.getElementById('expenseCategory').value = expense.category_id;
        document.getElementById('expenseAccount').value = expense.account_id || '';
    } else {
        document.getElementById('expenseModalTitle').textContent = 'Nova Despesa';
        const now = new Date();
        document.getElementById('expenseMonth').value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
        document.getElementById('expenseDate').value = todayLocalISODate();
    }

    modal.style.display = 'block';
}

function closeExpenseModal() {
    document.getElementById('expenseModal').style.display = 'none';
}

async function saveExpense(event) {
    event.preventDefault();

    const expenseId = document.getElementById('expenseId').value;
    const expenseAmount = parseFloat(document.getElementById('expenseAmount').value);
    const expenseMonth = document.getElementById('expenseMonth').value;
    const categoryId = document.getElementById('expenseCategory').value;

    const expenseData = {
        month: expenseMonth,
        date: document.getElementById('expenseDate').value || null,
        reason: document.getElementById('expenseReason').value,
        expense: expenseAmount,
        category_id: categoryId,
        account_id: document.getElementById('expenseAccount').value || null,
        current_value: 0,
        income: 0
    };

    // Verificar orçamento antes de salvar
    const budgetValidation = await checkBudgetLimit(expenseAmount, categoryId, expenseMonth);

    if (budgetValidation.exceedsBudget) {
        const confirmExceed = confirm(
            `ATENÇÃO: Esta despesa irá exceder o orçamento!\n\n` +
            `Categoria: ${budgetValidation.categoryName}\n` +
            `Orçamento atual: R$ ${formatCurrency(budgetValidation.budgetAmount)}\n` +
            `Já gasto: R$ ${formatCurrency(budgetValidation.spent)}\n` +
            `Nova despesa: R$ ${formatCurrency(expenseAmount)}\n` +
            `Total após esta despesa: R$ ${formatCurrency(budgetValidation.totalAfter)}\n` +
            `Excedente: R$ ${formatCurrency(budgetValidation.exceededAmount)}\n\n` +
            `Deseja continuar mesmo assim?`
        );

        if (!confirmExceed) {
            showToast('Operação cancelada pelo usuário', 'warning');
            return;
        }

        // Mostrar notificação de alerta
        showToast(`Orçamento da categoria "${budgetValidation.categoryName}" será excedido!`, 'warning');
    }

    // Mostrar loading
    const submitBtn = event.target.querySelector('button[type="submit"]');
    const originalText = submitBtn.textContent;
    submitBtn.disabled = true;
    submitBtn.textContent = 'Salvando...';

    try {
        if (expenseId) {
            await apiCall(`/api/transactions/${expenseId}`, {
                method: 'PUT',
                body: JSON.stringify(expenseData)
            });
            showToast('Despesa atualizada com sucesso!', 'success');
        } else {
            await apiCall('/api/transactions', {
                method: 'POST',
                body: JSON.stringify(expenseData)
            });
            showToast('Despesa salva com sucesso!', 'success');
        }

        closeExpenseModal();

        // Atualizar dados com refresh automático
        await refreshAllData();

        // Se excedeu o orçamento, mostrar aviso adicional
        if (budgetValidation.exceedsBudget) {
            setTimeout(() => {
                showToast('Revise os orçamentos das categorias em vermelho!', 'error');
            }, 2000);
        }

    } catch (error) {
        console.error('Erro ao salvar despesa:', error);
        showToast('Erro ao salvar despesa: ' + error.message, 'error');
    } finally {
        // Restaurar botão
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
    }
}

function editExpense(expenseId) {
    const expense = transactions.find(t => t._id === expenseId);
    if (expense) {
        openExpenseModal(expense);
    }
}

async function deleteExpense(expenseId) {
    if (!confirm('Tem certeza que deseja excluir esta despesa?')) {
        return;
    }

    try {
        await apiCall(`/api/transactions/${expenseId}`, {
            method: 'DELETE'
        });

        await loadTransactions();
        await loadAccounts(); // Recarrega as contas para atualizar os saldos
        updateOverview();
        showNotification('Despesa excluída com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao excluir despesa:', error);
        showNotification('Erro ao excluir despesa', 'error');
    }
}

// Budget Validation Functions
async function checkBudgetLimit(newExpenseAmount, categoryId, month) {
    // Encontrar orçamento para a categoria e mês
    const budget = budgets.find(b => b.category_id === categoryId && b.month === month);

    if (!budget) {
        return {
            hasBudget: false,
            exceedsBudget: false,
            categoryName: getCategoryName(categoryId),
            budgetAmount: 0,
            spent: 0,
            totalAfter: newExpenseAmount,
            exceededAmount: 0
        };
    }

    // Calcular valor já gasto (usando campo spent do backend se disponível)
    const spent = budget.spent !== undefined ? budget.spent :
        transactions
            .filter(t => t.month === month && t.category_id === categoryId)
            .reduce((sum, t) => sum + (t.expense || 0), 0);

    const totalAfter = spent + newExpenseAmount;
    const exceededAmount = Math.max(0, totalAfter - budget.amount);
    const exceedsBudget = totalAfter > budget.amount;

    return {
        hasBudget: true,
        exceedsBudget,
        categoryName: getCategoryName(categoryId),
        budgetAmount: budget.amount,
        spent,
        totalAfter,
        exceededAmount,
        percentage: (spent / budget.amount) * 100,
        newPercentage: (totalAfter / budget.amount) * 100
    };
}

function getCategoryName(categoryId) {
    const category = categories.find(c => c._id === categoryId);
    return category ? category.name : 'Categoria não encontrada';
}

// Enhanced Toast Notifications
// showNotification é usada em ~27 pontos do arquivo (reset de cartão, salvar
// receita/despesa/conta/categoria, transferências etc.) mas nunca tinha sido
// definida — só showToast existia. Isso gerava "showNotification is not
// defined" no console toda vez que uma dessas ações rodava. Mantemos as duas
// como sinônimos para não precisar reescrever todas as chamadas.
function showNotification(message, type = 'info', duration = 4000) {
    return showToast(message, type, duration);
}

function showToast(message, type = 'info', duration = 4000) {
    const toastContainer = getOrCreateToastContainer();

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;

    const icons = {
        success: fluxIcon('check'),
        error: fluxIcon('error'),
        warning: fluxIcon('warn'),
        info: fluxIcon('info')
    };

    toast.innerHTML = `
        <div class="toast-content">
            <span class="toast-icon">${icons[type] || icons.info}</span>
            <span class="toast-message">${escapeHtml(message)}</span>
            <button class="toast-close" onclick="this.parentElement.parentElement.remove()">×</button>
        </div>
    `;

    toastContainer.appendChild(toast);

    // Auto remove
    setTimeout(() => {
        if (toast.parentElement) {
            toast.style.animation = 'toastOut 0.3s ease';
            setTimeout(() => toast.remove(), 300);
        }
    }, duration);
}

function getOrCreateToastContainer() {
    let container = document.getElementById('toast-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'toast-container';
        container.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            z-index: 9999;
            display: flex;
            flex-direction: column;
            gap: 10px;
        `;
        document.body.appendChild(container);
    }
    return container;
}

// Refresh all data automatically
async function refreshAllData() {
    try {
        showToast('Atualizando dados...', 'info', 2000);

        await Promise.all([
            loadCategories(),
            loadTransactions(),
            loadIncomes(),
            loadBudgets(),
            loadAccounts(),
            loadGoals(),
            loadTransfers()
        ]);

        // Usar a função centralizada de atualização
        await updateAllDisplays();

        showToast('Dados atualizados!', 'success', 2000);
    } catch (error) {
        console.error('Erro ao atualizar dados:', error);
        showToast('Erro ao atualizar alguns dados', 'error');
    }
}

// Budget Functions
function displayBudgets(filtered = budgets) {
    const container = document.getElementById('budgetsList');

    // Aguardar um pouco se os dados ainda não estiverem carregados
    if (categories.length === 0 || transactions.length === 0) {
        console.log('⏳ Aguardando carregamento de dados para exibir orçamentos...');
        setTimeout(() => displayBudgets(filtered), 200);
        return;
    }

    if (filtered.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: var(--text-secondary);">Nenhum orçamento encontrado</p>';
        return;
    }

    container.innerHTML = filtered.map(budget => {
        const category = categories.find(c => c._id === budget.category_id);
        const categoryName = category ? category.name : 'Categoria não encontrada';

        // Usar o campo 'spent' do backend ou calcular se não existir
        const spent = budget.spent !== undefined ? budget.spent :
            transactions
                .filter(t => t.month === budget.month && t.category_id === budget.category_id)
                .reduce((sum, t) => sum + (t.expense || 0), 0);

        const percentage = (spent / budget.amount) * 100;
        const remaining = budget.amount - spent;

        let progressClass = '';
        if (percentage >= 90) progressClass = 'danger';
        else if (percentage >= 70) progressClass = 'warning';

        return `
            <div class="budget-card">
                <div class="budget-header">
                    <h4>${escapeHtml(categoryName)}</h4>
                    <span class="budget-amount">R$ ${formatCurrency(budget.amount)}</span>
                </div>
                <div class="budget-progress">
                    <div class="progress-bar">
                        <div class="progress-fill ${progressClass}" style="width: ${Math.min(percentage, 100)}%"></div>
                    </div>
                    <div class="progress-text">
                        ${percentage.toFixed(1)}% usado - R$ ${formatCurrency(spent)} de R$ ${formatCurrency(budget.amount)}
                        ${remaining < 0 ? `<br><span style="color: var(--danger);">Excedido: R$ ${formatCurrency(Math.abs(remaining))}</span>` : ''}
                    </div>
                </div>
                <div class="budget-actions">
                    <button onclick="editBudget('${budget._id}')" class="btn-secondary" style="padding: 0.5rem 1rem; font-size: 0.875rem;">
                        Editar
                    </button>
                    <button onclick="deleteBudget('${budget._id}')" class="btn-danger">
                        Excluir
                    </button>
                </div>
            </div>
        `;
    }).join('');
}

function filterBudgets() {
    const monthFilter = document.getElementById('budgetMonthFilter').value;

    let filtered = budgets;
    if (monthFilter) {
        filtered = budgets.filter(b => b.month === monthFilter);
    }

    displayBudgets(filtered);
}

function openBudgetModal(budget = null) {
    const modal = document.getElementById('budgetModal');
    const form = document.getElementById('budgetForm');

    form.reset();

    if (budget) {
        document.getElementById('budgetModalTitle').textContent = 'Editar Orçamento';
        document.getElementById('budgetId').value = budget._id;
        document.getElementById('budgetMonth').value = budget.month;
        document.getElementById('budgetCategory').value = budget.category_id;
        document.getElementById('budgetAmount').value = budget.amount;
    } else {
        document.getElementById('budgetModalTitle').textContent = 'Novo Orçamento';
        const now = new Date();
        document.getElementById('budgetMonth').value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
    }

    modal.style.display = 'block';
}

function closeBudgetModal() {
    document.getElementById('budgetModal').style.display = 'none';
}

async function saveBudget(event) {
    event.preventDefault();

    const budgetId = document.getElementById('budgetId').value;
    const budgetData = {
        month: document.getElementById('budgetMonth').value,
        category_id: document.getElementById('budgetCategory').value,
        amount: parseFloat(document.getElementById('budgetAmount').value)
    };

    try {
        if (budgetId) {
            await apiCall(`/api/budgets/${budgetId}`, {
                method: 'PUT',
                body: JSON.stringify(budgetData)
            });
        } else {
            await apiCall('/api/budgets', {
                method: 'POST',
                body: JSON.stringify(budgetData)
            });
        }

        closeBudgetModal();
        await loadBudgets();
    } catch (error) {
        console.error('Erro ao salvar orçamento:', error);
    }
}

function editBudget(budgetId) {
    const budget = budgets.find(b => b._id === budgetId);
    if (budget) {
        openBudgetModal(budget);
    }
}

async function deleteBudget(budgetId) {
    if (!confirm('Tem certeza que deseja excluir este orçamento?')) {
        return;
    }

    try {
        await apiCall(`/api/budgets/${budgetId}`, {
            method: 'DELETE'
        });

        await loadBudgets();
    } catch (error) {
        console.error('Erro ao excluir orçamento:', error);
    }
}

// =====================================================
// ACCOUNT FUNCTIONS (COM SUPORTE A CARTÃO DE CRÉDITO)
// =====================================================

function displayAccounts() {
    const container = document.getElementById('accountsList');

    if (accounts.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: var(--text-secondary);">Nenhuma conta encontrada</p>';
        return;
    }

    const typeLabels = {
        'corrente': 'Conta Corrente',
        'poupanca': 'Poupança',
        'cartao': 'Cartão de Crédito',
        'investimento': 'Investimento'
    };

    container.innerHTML = accounts.map(account => {
        const isCreditCard = account.type === 'cartao';

        // Informações específicas de cartão de crédito
        let creditCardInfo = '';
        let creditCardActions = '';

        if (isCreditCard) {
            const creditLimit = account.credit_limit || 0;
            const balance = account.balance || 0;
            const usedLimit = creditLimit - balance;
            const usagePercentage = creditLimit > 0 ? (usedLimit / creditLimit) * 100 : 0;
            const closingDay = account.closing_day || 1;

            const daysUntilClosing = daysToClosing(closingDay);

            // Determinar classe de progresso
            let progressClass = '';
            if (usagePercentage >= 90) progressClass = 'danger';
            else if (usagePercentage >= 70) progressClass = 'warning';

            creditCardInfo = `
                <div class="credit-card-info-display">
                    <div class="credit-limit-info">
                        <span class="label">Limite Total:</span>
                        <span class="value">R$ ${formatCurrency(creditLimit)}</span>
                    </div>
                    <div class="credit-usage-bar">
                        <div class="progress-bar">
                            <div class="progress-fill ${progressClass}" style="width: ${Math.min(usagePercentage, 100)}%"></div>
                        </div>
                        <div class="usage-text">
                            <span>Usado: R$ ${formatCurrency(usedLimit)} (${usagePercentage.toFixed(1)}%)</span>
                            <span>Disponível: R$ ${formatCurrency(balance)}</span>
                        </div>
                    </div>
                    <div class="closing-day-info">
                        <span class="label">Fechamento</span>
                        <span class="value">Dia ${closingDay} (${daysUntilClosing === 0 ? 'Hoje!' : `em ${daysUntilClosing} dias`})</span>
                    </div>
                </div>
            `;

            creditCardActions = account.hybrid_limit_at ? '' : `
                <button onclick="resetCreditCard('${account._id}')" class="btn-success" title="Restaurar limite do cartão">
                    Resetar limite
                </button>
            `;
        }

        return `
            <div class="account-card ${isCreditCard ? 'credit-card-account' : ''}" data-account-id="${account._id}">
                <div class="account-header">
                    <h4>${escapeHtml(account.name)}</h4>
                    <span class="account-type">${escapeHtml(typeLabels[account.type] || account.type)}</span>
                </div>
                ${bankPanel.badge(account)}
                <div class="account-balance ${account.balance < 0 ? 'negative' : ''} ${isCreditCard ? 'credit-card-balance' : ''}">
                    ${isCreditCard ? 'Disponível: ' : ''}R$ ${formatCurrency(account.balance || 0)}
                </div>
                ${creditCardInfo}
                <div class="account-actions">
                    <button class="card-tool edit" aria-label="Editar conta ${escapeHtml(account.name)}" title="Editar conta" onclick="editAccount('${account._id}')"><svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l4 4 M4 20l5-1L21 7l-4-4L5 15z"/></svg>Editar</button>
                    ${creditCardActions}
                    <button class="card-tool delete" aria-label="Excluir conta ${escapeHtml(account.name)}" title="Excluir conta" onclick="deleteAccount('${account._id}')"><svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7"/></svg>Excluir</button>
                </div>
            </div>
        `;
    }).join('');
}

function openAccountModal(account = null) {
    const modal = document.getElementById('accountModal');
    const form = document.getElementById('accountForm');

    form.reset();

    document.getElementById('accountId').value = account?._id || '';
    initializeClosingDaySelect();

    if (account) {
        document.getElementById('accountModalTitle').textContent = 'Editar Conta';
        document.getElementById('accountId').value = account._id;
        document.getElementById('accountName').value = account.name;
        document.getElementById('accountType').value = account.type;

        // Arredonda para 2 casas antes de exibir: o saldo guardado pode ter
        // resíduo de ponto flutuante quase-zero (ex: 1.27e-11) que aparecia
        // em notação científica no campo. Editar esta conta SALVA de volta
        // o valor deste campo como o saldo atual — por isso o rótulo do
        // modal também é ajustado pra "Saldo Atual" ao editar (não é um
        // "saldo inicial" isolado, é o saldo em uso agora).
        const currentBalance = Math.round((account.balance || 0) * 100) / 100;
        document.getElementById('accountBalance').value = currentBalance === 0 ? 0 : currentBalance;

        const balanceLabel = document.querySelector('label[for="accountBalance"]');
        if (balanceLabel) balanceLabel.textContent = 'Saldo Atual (R$):';

        // Campos de cartão de crédito
        if (account.type === 'cartao') {
            document.getElementById('accountCreditLimit').value = account.credit_limit || 0;
            document.getElementById('accountClosingDay').value = account.closing_day || 1;
        }
    } else {
        document.getElementById('accountModalTitle').textContent = 'Nova Conta';
        const balanceLabel = document.querySelector('label[for="accountBalance"]');
        if (balanceLabel) balanceLabel.textContent = 'Saldo Inicial (R$):';
    }

    // Atualizar visibilidade dos campos
    toggleCreditCardFields();

    modal.style.display = 'block';
}

function closeAccountModal() {
    document.getElementById('accountModal').style.display = 'none';
}

async function saveAccount(event) {
    event.preventDefault();

    const accountId = document.getElementById('accountId').value;
    const accountType = document.getElementById('accountType').value;

    const accountData = {
        name: document.getElementById('accountName').value,
        type: accountType
    };

    // Adicionar campos específicos baseado no tipo
    if (accountType === 'cartao') {
        const creditLimit = parseFloat(document.getElementById('accountCreditLimit').value) || 0;
        const closingDay = parseInt(document.getElementById('accountClosingDay').value) || 1;

        accountData.credit_limit = creditLimit;
        accountData.closing_day = closingDay;
        // O servidor preserva o valor já utilizado ao editar o limite.
    } else {
        const balance = Math.round((parseFloat(document.getElementById('accountBalance').value) || 0) * 100) / 100;
        const original = accounts.find(a => a._id === accountId);
        if (!original || original.type === 'cartao' || Math.round(original.balance * 100) !== Math.round(balance * 100)) {
            accountData.balance = balance;
        }
    }

    try {
        if (accountId) {
            await apiCall(`/api/accounts/${accountId}`, {
                method: 'PUT',
                body: JSON.stringify(accountData)
            });
            showNotification('Conta atualizada com sucesso!', 'success');
        } else {
            await apiCall('/api/accounts', {
                method: 'POST',
                body: JSON.stringify(accountData)
            });
            showNotification('Conta criada com sucesso!', 'success');
        }

        closeAccountModal();
        await loadAccounts();
        updateOverview();
    } catch (error) {
        console.error('Erro ao salvar conta:', error);
        showNotification('Erro ao salvar conta', 'error');
    }
}

function editAccount(accountId) {
    const account = accounts.find(a => a._id === accountId);
    if (account) {
        openAccountModal(account);
    }
}

async function deleteAccount(accountId) {
    if (!confirm('Tem certeza que deseja excluir esta conta?')) {
        return;
    }

    try {
        await apiCall(`/api/accounts/${accountId}`, {
            method: 'DELETE'
        });

        await loadAccounts();
        updateOverview();
        showNotification('Conta excluída com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao excluir conta:', error);
        showNotification(error.message || 'Erro ao excluir conta', 'error');
    }
}












// Category Functions
function displayCategories() {
    const container = document.getElementById('categoriesList');

    if (categories.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: var(--text-secondary);">Nenhuma categoria encontrada</p>';
        return;
    }

    container.innerHTML = categories.map(category => {
        // Conta quantas transações e orçamentos usam esta categoria
        const transactionsCount = transactions.filter(t => t.category_id === category._id).length;
        const budgetsCount = budgets.filter(b => b.category_id === category._id).length;
        const totalUsage = transactionsCount + budgetsCount;

        return `
            <div class="category-card">
                <div class="category-header">
                    <span class="category-symbol">${categorySymbol(category)}</span><h4>${escapeHtml(category.name)}</h4>
                    <div class="category-actions">
                        <button class="card-tool edit" aria-label="Editar categoria ${escapeHtml(category.name)}" title="Editar categoria" onclick="editCategory('${escapeHtml(category._id)}')"><svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l4 4 M4 20l5-1L21 7l-4-4L5 15z"/></svg></button>
                        <button class="card-tool delete" aria-label="Excluir categoria ${escapeHtml(category.name)}" ${totalUsage > 0 ? 'disabled title="Categoria em uso"' : 'title="Excluir categoria"'} onclick="deleteCategory('${escapeHtml(category._id)}')"><svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7"/></svg></button>
                    </div>
                </div>
                ${category.description ? `<div class="category-description">${escapeHtml(category.description)}</div>` : ''}
                <div class="category-usage">
                    <span>${transactionsCount} ${transactionsCount === 1 ? 'transação' : 'transações'}</span>
                    <span>${budgetsCount} ${budgetsCount === 1 ? 'orçamento' : 'orçamentos'}</span>
                </div>
            </div>
        `;
    }).join('');
}

const categoryIconLabels = {
    auto: 'Automático', food: 'Alimentação', cart: 'Compras', car: 'Transporte',
    home: 'Casa', health: 'Saúde', book: 'Educação', play: 'Lazer',
    shirt: 'Roupas', grid: 'Outros', work: 'Trabalho', trend: 'Investimentos',
    card: 'Cartão', bill: 'Contas', calendar: 'Calendário', goal: 'Meta', tag: 'Etiqueta'
};

function categoryChoice(category) {
    // Compatibilidade com servidores antigos que ainda não retornam o campo icon.
    const key = category?.icon ?? (category?._id && localStorage.getItem('fluxy.icon.' + category._id));
    return Object.hasOwn(categoryIconLabels, key) ? key : 'auto';
}

function categorySymbol(category) {
    const key = categoryChoice(category);
    return key === 'auto' ? getCategoryIcon(category.name) : fluxIcon(key);
}

function setupCategoryIcons(category) {
    const picker = document.getElementById('categoryIcons');
    const name = document.getElementById('categoryName');
    const selected = categoryChoice(category);
    picker.innerHTML = Object.entries(categoryIconLabels).map(([key, label]) => `
        <label title="${label}">
            <input type="radio" name="categoryIcon" value="${key}" aria-label="${label}" ${selected === key ? 'checked' : ''}>
            <span>${key === 'auto' ? '<i id="automaticIcon"></i>Automático' : fluxIcon(key)}</span>
        </label>`).join('');
    const refresh = () => {
        document.getElementById('automaticIcon').innerHTML = getCategoryIcon(name.value);
        document.getElementById('iconChoice').textContent = categoryIconLabels[picker.querySelector(':checked').value];
    };
    picker.onchange = name.oninput = refresh;
    refresh();
}

function openCategoryModal(category = null) {
    const modal = document.getElementById('categoryModal');
    const form = document.getElementById('categoryForm');

    form.reset();
    document.getElementById('categoryId').value = category?._id || '';

    if (category) {
        document.getElementById('categoryModalTitle').textContent = 'Editar Categoria';
        document.getElementById('categoryId').value = category._id;
        document.getElementById('categoryName').value = category.name;
        document.getElementById('categoryDescription').value = category.description || '';
    } else {
        document.getElementById('categoryModalTitle').textContent = 'Nova Categoria';
    }

    setupCategoryIcons(category);
    modal.style.display = 'block';
}

function closeCategoryModal() {
    document.getElementById('categoryModal').style.display = 'none';
}

async function saveCategory(event) {
    event.preventDefault();

    const categoryId = document.getElementById('categoryId').value;
    const categoryData = {
        icon: document.querySelector('#categoryIcons :checked').value,
        name: document.getElementById('categoryName').value,
        description: document.getElementById('categoryDescription').value
    };

    try {
        let savedId = categoryId;
        if (categoryId) {
            await apiCall(`/api/categories/${categoryId}`, {
                method: 'PUT',
                body: JSON.stringify(categoryData)
            });
            showNotification('Categoria atualizada com sucesso!', 'success');
        } else {
            const created = await apiCall('/api/categories', {
                method: 'POST',
                body: JSON.stringify(categoryData)
            });
            savedId = created.id;
            showNotification('Categoria criada com sucesso!', 'success');
        }

        await loadCategories();
        const saved = categories.find(c => c._id === savedId);
        if (saved) {
            const key = 'fluxy.icon.' + savedId;
            if (saved.icon === categoryData.icon) localStorage.removeItem(key);
            else {
                localStorage.setItem(key, categoryData.icon);
                showNotification('Servidor antigo. Ícone salvo apenas neste navegador.', 'warning');
            }
        }
        displayCategories();
        updateCategorySelects();
        closeCategoryModal();
        updateOverview();
    } catch (error) {
        console.error('Erro ao salvar categoria:', error);
        showNotification(error.message || 'Erro ao salvar categoria', 'error');
    }
}

async function editCategory(categoryId) {
    const category = categories.find(c => c._id === categoryId);
    if (category) {
        openCategoryModal(category);
    }
}

async function deleteCategory(categoryId) {
    if (!confirm('Tem certeza que deseja excluir esta categoria?')) {
        return;
    }

    try {
        await apiCall(`/api/categories/${categoryId}`, {
            method: 'DELETE'
        });

        await loadCategories();
        displayCategories();
        updateCategorySelects();
        showNotification('Categoria excluída com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao excluir categoria:', error);
        showNotification(error.message || 'Erro ao excluir categoria', 'error');
    }
}

// Comparison Functions
async function compareMonths() {
    const month1 = document.getElementById('compareMonth1').value;
    const month2 = document.getElementById('compareMonth2').value;

    if (!month1 || !month2) {
        showToast('Selecione dois meses para comparar', 'warning');
        return;
    }

    // Calculate data for both months
    const data1 = calculateMonthData(month1);
    const data2 = calculateMonthData(month2);

    const container = document.getElementById('comparisonResults');

    const items = [
        { label: 'Receitas', value1: data1.income, value2: data2.income },
        { label: 'Despesas', value1: data1.expenses, value2: data2.expenses },
        { label: 'Economia', value1: data1.savings, value2: data2.savings }
    ];

    container.innerHTML = items.map(item => {
        const diff = item.value2 - item.value1;
        const diffPercent = item.value1 !== 0 ? ((diff / item.value1) * 100).toFixed(1) : 0;
        const isPositive = diff >= 0;

        return `
            <div class="comparison-item">
                <h4>${item.label}</h4>
                <div class="comparison-values">
                    <span>R$ ${formatCurrency(item.value1)}</span>
                    <span>→</span>
                    <span>R$ ${formatCurrency(item.value2)}</span>
                </div>
                <div class="comparison-change ${isPositive ? 'positive' : 'negative'}">
                    ${isPositive ? '↑' : '↓'} R$ ${formatCurrency(Math.abs(diff))} (${Math.abs(diffPercent)}%)
                </div>
            </div>
        `;
    }).join('');
}

function calculateMonthData(month) {
    const monthIncomes = incomes.filter(i => i.month === month);
    const monthExpenses = transactions.filter(t => t.month === month);

    const income = monthIncomes.reduce((sum, i) => sum + (i.amount || 0), 0);
    const expenses = monthExpenses.reduce((sum, t) => sum + (t.expense || 0), 0);
    const savings = income - expenses;

    return { income, expenses, savings };
}

// Plugin próprio (sem dependência externa) para desenhar o % em cada fatia
// de gráficos do tipo doughnut/pie. Qualquer erro interno é engolido para
// nunca quebrar o desenho do gráfico em si.
const percentageLabelsPlugin = {
    id: 'percentageLabels',
    afterDraw(chart) {
        try {
            if (chart.config.type !== 'doughnut' && chart.config.type !== 'pie') return;
            const opts = chart.options.plugins && chart.options.plugins.percentageLabels;
            if (!opts || opts.display === false) return;

            const meta = chart.getDatasetMeta(0);
            if (!meta || !meta.data || meta.data.length === 0) return;

            const dataArr = (chart.data.datasets[0] && chart.data.datasets[0].data) || [];
            const total = dataArr.reduce((sum, v) => sum + (v || 0), 0);
            if (!total) return;

            const { ctx } = chart;
            ctx.save();
            ctx.font = '700 12px Inter, sans-serif';
            ctx.fillStyle = '#14202a';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';

            meta.data.forEach((arc, i) => {
                const value = dataArr[i] || 0;
                const pct = (value / total) * 100;
                if (!chart.getDataVisibility(i) || pct < 7 || arc.outerRadius < 90) return;
                const pos = arc.tooltipPosition();
                ctx.fillText(pct.toFixed(1).replace('.', ',') + '%', pos.x, pos.y);
            });
            ctx.restore();
        } catch (e) {
            // silencioso: rótulo é decorativo, nunca deve derrubar o gráfico
        }
    }
};
if (typeof Chart !== 'undefined') {
    try { Chart.register(percentageLabelsPlugin); } catch (e) { console.error('Erro ao registrar plugin de rótulos %:', e); }
}

// Charts Functions
function initializeCharts() {
    try { createMonthlyTrendChart(); } catch (e) { console.error('Erro ao criar gráfico Evolução Mensal:', e); }
    try { createCategoryPieChart(); } catch (e) { console.error('Erro ao criar gráfico Gastos por Categoria:', e); }
    try { createAnnualChart(); } catch (e) { console.error('Erro ao criar gráfico Economia Anual:', e); }
    try { createExpenseDistributionChart(); updateChartsTheme(); } catch (e) { console.error('Erro ao criar gráfico Distribuição de Despesas:', e); }
}

let trendChartType = 'bar';

function buildTrendDatasets() {
    if (trendChartType === 'line') {
        return [
            {
                label: 'Receitas',
                data: [],
                borderColor: () => chartToken('--ink-chart'),
                backgroundColor: () => chartToken('--ink-chart') + '21',
                fill: true,
                tension: 0.4
            },
            {
                label: 'Despesas',
                data: [],
                borderColor: () => chartToken('--spend-chart'),
                backgroundColor: () => chartToken('--spend-chart') + '21',
                fill: true,
                tension: 0.4
            }
        ];
    }
    return [
        {
            label: 'Receitas',
            data: [],
            backgroundColor: () => chartToken('--ink-chart'),
            borderRadius: 6,
            maxBarThickness: 28
        },
        {
            label: 'Despesas',
            data: [],
            backgroundColor: () => chartToken('--spend-chart'),
            borderRadius: 6,
            maxBarThickness: 28
        }
    ];
}

function createMonthlyTrendChart() {
    const ctx = document.getElementById('monthlyTrendChart');
    if (!ctx) return;

    charts.monthlyTrend = new Chart(ctx.getContext('2d'), {
        type: trendChartType,
        data: {
            labels: [],
            datasets: buildTrendDatasets()
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'bottom',
                    labels: {
                        usePointStyle: true,
                        pointStyle: 'circle',
                        boxWidth: 8,
                        padding: 16
                    }
                }
            },
            scales: {
                x: {
                    grid: { display: false }
                },
                y: {
                    beginAtZero: true,
                    grid: { color: 'rgba(148, 163, 184, 0.15)' },
                    ticks: {
                        callback: function(value) {
                            return value >= 1000
                                ? 'R$ ' + (value / 1000).toLocaleString('pt-BR') + 'k'
                                : 'R$ ' + value.toLocaleString('pt-BR');
                        }
                    }
                }
            }
        }
    });
}

function createCategoryPieChart() {
    const ctx = document.getElementById('categoryPieChart');
    if (!ctx) return;

    charts.categoryPie = new Chart(ctx.getContext('2d'), {
        type: 'doughnut',
        data: {
            labels: [],
            datasets: [{
                data: [],
                backgroundColor: [],
                borderColor: () => chartToken('--bg-card'),
                borderWidth: 2
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {display:false},
                percentageLabels: {}
            }
        }
    });
}

function chartToken(name) {
    return getComputedStyle(document.body).getPropertyValue(name).trim();
}

function createAnnualChart() {
    const canvas = document.getElementById('annualChart');
    if (!canvas) return;
    charts.annual = new Chart(canvas, {
        type: 'bar',
        data: { labels: [], datasets: [{
            label: 'Economia', data: [], maxBarThickness: 32, borderRadius: 7,
            backgroundColor: ctx => chartToken(ctx.raw < 0 ? '--loss' : '--gain')
        }] },
        options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { legend: { display: false }, tooltip: { callbacks: {
                label: ctx => ' Economia: R$ ' + formatCurrency(ctx.raw)
            } } },
            scales: {
                x: { grid: {display:false}, border:{display:false}, ticks:{maxRotation:0} },
                y: { beginAtZero:true, border:{display:false, dash:[4,4]},
                    ticks:{maxTicksLimit:7, callback: v => 'R$ ' + (Math.abs(v)>=1000 ? (v/1000).toLocaleString('pt-BR')+'k' : v)}
                }
            }
        }
    });
}

function createExpenseDistributionChart() {
    const canvas = document.getElementById('expenseDistributionChart');
    if (!canvas) return;
    charts.expenseDistribution = new Chart(canvas, {
        type:'doughnut',
        data:{ labels:[], datasets:[{data:[], backgroundColor:[], borderWidth:0, spacing:2, borderRadius:4}] },
        options:{
            responsive:true, maintainAspectRatio:false, cutout:'72%', layout:{padding:6},
            plugins:{legend:{display:false},percentageLabels:false,tooltip:{callbacks:{
                label: ctx => ' R$ ' + formatCurrency(ctx.raw)
            }}}
        }
    });
}

function spendingBreakdown(entries) {
    const totals = new Map();
    const names = new Map(categories.map(c => [c._id,c.name]));
    for (const row of entries) {
        const label = names.get(row.category_id) || (row.reason?.startsWith('Transferência:') ? 'Transferência' : 'Outros');
        totals.set(label, (totals.get(label) || 0) + (row.expense || 0));
    }
    const palette = ['#78b8e8','#69ceaf','#ffa58d','#eac964','#b6a1f2','#54bfc7','#e891b5',
        '#6685d7','#b3d483','#e59e5b','#8ea6b7','#ca83d7','#4fa990','#da7775','#a2c8f2'];
    return Array.from(totals, ([name,value]) => ({name,value}))
        .filter(r => r.value > 0).sort((a,b) => b.value-a.value)
        .map((r,i) => ({...r, color:palette[i] || 'hsl(' + ((i*137)%360) + ',60%,65%)'}));
}

function drawSpending(chart, rows) {
    chart.data.labels.forEach((_,i) => {
        if (!chart.getDataVisibility(i)) chart.toggleDataVisibility(i);
    });
    chart.data.labels = rows.map(r => r.name);
    chart.data.datasets[0].data = rows.map(r => r.value);
    chart.data.datasets[0].backgroundColor = rows.map(r => r.color);
    chart.update();
}

function shareText(value,total) {
    const pct = total ? value*100/total : 0;
    return pct > 0 && pct < 0.1 ? '<0,1%' : pct.toLocaleString('pt-BR',{maximumFractionDigits:1})+'%';
}

function updateOverviewCharts() {
    try { updateMonthlyTrendChart(); } catch (e) { console.error('Erro ao atualizar gráfico Evolução Mensal:', e); }
    try { updateCategoryPieChart(); } catch (e) { console.error('Erro ao atualizar gráfico Gastos por Categoria:', e); }
    try { updateAnnualChart(); } catch (e) { console.error('Erro ao atualizar gráfico Economia Anual:', e); }
    try { updateExpenseDistributionChart(); } catch (e) { console.error('Erro ao atualizar gráfico Distribuição de Despesas:', e); }
}

let trendChartMonths = 6;

function updateMonthlyTrendChart() {
    if (!charts.monthlyTrend) return;

    const months = [];
    const now = new Date();
    for (let i = trendChartMonths - 1; i >= 0; i--) {
        const date = new Date(now.getFullYear(), now.getMonth() - i, 1);
        months.push(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`);
    }

    const incomeData = months.map(month => {
        return incomes
            .filter(i => i.month === month)
            .reduce((sum, i) => sum + (i.amount || 0), 0);
    });

    const expenseData = months.map(month => {
        return transactions
            .filter(t => t.month === month)
            .reduce((sum, t) => sum + (t.expense || 0), 0);
    });

    const labels = months.map(month => {
        const [year, m] = month.split('-');
        const date = new Date(year, m - 1);
        return date.toLocaleDateString('pt-BR', { month: 'short' }).replace(/^\w/, c => c.toUpperCase());
    });

    const net = incomeData.map((value, i) => value - expenseData[i]);
    const low = Math.min(...net);
    const range = Math.max(...net) - low;
    const points = net.map((value, i) => {
        const y = range ? 27 - 24 * (value - low) / range : 15;
        return (2 + 96 * i / (net.length - 1)) + ',' + y;
    });
    document.getElementById('balanceTrend').innerHTML =
        '<polyline fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" points="' + points.join(' ') + '"/>';

    charts.monthlyTrend.data.labels = labels;
    charts.monthlyTrend.data.datasets[0].data = incomeData;
    charts.monthlyTrend.data.datasets[1].data = expenseData;
    charts.monthlyTrend.update();
}

function updateCategoryPieChart() {
    if (!charts.categoryPie) return;

    const currentMonth = todayLocalISODate().slice(0, 7);
    const monthExpenses = transactions.filter(t => t.month === currentMonth);

    const rows = spendingBreakdown(monthExpenses);
    document.getElementById('categoryEmpty').hidden = rows.length > 0;
    drawSpending(charts.categoryPie, rows);
    const total = rows.reduce((sum,r) => sum+r.value,0);
    const key = document.getElementById('monthKey');
    key.innerHTML = rows.map((r,i) =>
        '<button type="button" data-slice="'+i+'" aria-pressed="true"><i style="background:'+r.color+'"></i><span>'+
        escapeHtml(r.name)+'</span><b>'+escapeHtml(shareText(r.value,total))+'</b></button>').join('');
    bindSlices(key, charts.categoryPie);

    // Se a visão em lista estiver ativa, mantém ela sincronizada com os novos dados
    const listView = document.getElementById('categoryListView');
    if (listView && listView.style.display !== 'none') {
        renderCategoryListView();
    }
}

function updateAnnualChart() {
    if (!charts.annual) return;

    const months = [];
    const now = new Date();
    for (let i = 11; i >= 0; i--) {
        const date = new Date(now.getFullYear(), now.getMonth() - i, 1);
        months.push(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`);
    }

    const savingsData = months.map(month => {
        const income = incomes
            .filter(i => i.month === month)
            .reduce((sum, i) => sum + (i.amount || 0), 0);
        const expense = transactions
            .filter(t => t.month === month)
            .reduce((sum, t) => sum + (t.expense || 0), 0);
        return income - expense;
    });

    const labels = months.map(month => {
        const [year, m] = month.split('-');
        const date = new Date(year, m - 1);
        return date.toLocaleDateString('pt-BR', { month: 'short' });
    });

    animateMoney('annualNet', savingsData.reduce((sum,v) => sum+v,0));
    charts.annual.data.labels = labels;
    charts.annual.data.datasets[0].data = savingsData;
    charts.annual.update();
}

function updateExpenseDistributionChart() {
    const chart = charts.expenseDistribution;
    if (!chart) return;
    const rows = spendingBreakdown(transactions);
    const total = rows.reduce((sum,r) => sum + r.value,0);
    animateMoney('distributionTotal', total);
    document.getElementById('ringLabel').innerHTML = '<strong>' + rows.length + '</strong>' +
        (rows.length === 1 ? 'categoria' : 'categorias');
    document.getElementById('distributionList').innerHTML = rows.map((r,i) =>
        '<button type="button" data-slice="'+i+'" aria-pressed="true"><i style="background:'+r.color+'"></i><span>'+
        escapeHtml(r.name)+'<small>R$ '+formatCurrency(r.value)+'</small></span><b>'+
        escapeHtml(shareText(r.value,total))+'</b></button>').join('') || 'Sem despesas registradas';
    drawSpending(chart, rows);
    bindSlices(document.getElementById('distributionList'), chart);
}

function bindSlices(list, chart) {
    list.onclick = event => {
        const btn = event.target.closest('button[data-slice]');
        if (!btn) return;
        const index = Number(btn.dataset.slice);
        chart.toggleDataVisibility(index);
        btn.setAttribute('aria-pressed', String(chart.getDataVisibility(index)));
        chart.update();
    };
}

function updateChartsTheme() {
    const isDark = document.body.getAttribute('data-theme') === 'dark';
    const textColor = chartToken('--text-secondary');
    const gridColor = chartToken('--border');

    Object.values(charts).forEach(chart => {
        if (chart && chart.options) {
            if (chart.options.plugins && chart.options.plugins.legend) {
                chart.options.plugins.legend.labels ??= {};
                chart.options.plugins.legend.labels.color = textColor;
            }

            if (chart.options.scales) {
                ['x', 'y'].forEach(axis => {
                    if (chart.options.scales[axis]) {
                        chart.options.scales[axis].ticks ??= {};
                        chart.options.scales[axis].ticks.color = textColor;
                        chart.options.scales[axis].grid ??= {};
                        chart.options.scales[axis].grid.color = ctx => ctx.tick?.value === 0 ? chartToken('--border-strong') : gridColor;
                    }
                });
            }

            chart.stop();
            chart.update('none');
        }
    });
}

// Export Functions
async function exportData(format) {
    try {
        const response = await fetch(`${API_BASE}/api/export/${format}`, {
            headers: {
                'Authorization': `Bearer ${localStorage.getItem('token')}`
            }
        });

        if (!response.ok) {
            throw new Error('Erro ao exportar dados');
        }

        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.style.display = 'none';
        a.href = url;

        const date = todayLocalISODate();
        a.download = `financeiro_${date}.${format === 'excel' ? 'xlsx' : format}`;

        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
    } catch (error) {
        console.error('Erro ao exportar:', error);
        showToast('Erro ao exportar dados', 'error');
    }
}

// Import Functions
async function handleImport(event) {
    const file = event.target.files[0];
    if (!file) return;

    const accountSelect = document.getElementById('importAccountSelect');
    const accountId = accountSelect ? accountSelect.value : '';

    if (!accountId) {
        showNotification('Selecione a conta de destino antes de importar.', 'warning');
        event.target.value = '';
        return;
    }

    const formData = new FormData();
    formData.append('file', file);
    formData.append('account_id', accountId);

    try {
        const response = await fetch(`${API_BASE}/api/import`, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${localStorage.getItem('token')}`
            },
            body: formData
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.message || 'Erro ao importar dados');
        }

        showNotification(`Importação concluída! ${data.imported} registro(s) importado(s).`, 'success');

        // Recarrega tudo: transações novas + saldo da conta recalculado no backend
        await Promise.all([loadTransactions(), loadIncomes(), loadAccounts(), loadCategories(), loadGoals()]);
        await updateAllDisplays();
    } catch (error) {
        console.error('Erro ao importar:', error);
        showNotification(error.message || 'Erro ao importar dados', 'error');
    } finally {
        event.target.value = '';
    }
}

// Utility Functions
const moneyFormatter = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const moneyAnimations = new WeakMap();
const moneyObserver = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(entries => {
    for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        moneyObserver.unobserve(entry.target);
        moneyAnimations.get(entry.target)?.start();
    }
});

function animateMoney(id, value, restart = false) {
    const node = document.getElementById(id);
    const target = Number.isFinite(Number(value)) ? Number(value) : 0;
    const previous = moneyAnimations.get(node);
    if (!restart && previous?.target === target) return;
    if (node.dataset) node.dataset.moneyCounter = '';
    if (previous?.frame) cancelAnimationFrame(previous.frame);
    const from = restart ? 0 : (previous?.current ?? 0);
    const state = { target, current: from };
    moneyAnimations.set(node, state);
    const render = amount => {
        state.current = amount;
        node.textContent = 'R$ ' + formatCurrency(amount);
    };
    state.start = () => {
        if (from === target || !window.requestAnimationFrame || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
            render(target);
            return;
        }
        const start = performance.now();
        const tick = now => {
            const progress = Math.max(0, (now - start) / 1200);
            if (progress >= 1) return render(target);
            render(target + (from - target) * (1 - progress) ** 3);
            state.frame = requestAnimationFrame(tick);
        };
        tick(start);
    };
    if (moneyObserver && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        render(from);
        moneyObserver.observe(node);
    } else {
        state.start();
    }
}

function formatCurrency(value) {
    let v = Number(value);
    if (!Number.isFinite(v)) v = 0;      // null/undefined/NaN/Infinity -> 0
    v = Math.round(v * 100) / 100;       // arredonda para centavos ANTES de checar zero
    if (v === 0) v = 0;                  // -0.003 vira -0 depois do round; normaliza pra 0 positivo
    return moneyFormatter.format(v);
}

function formatMonth(monthString) {
    const [year, month] = monthString.split('-');
    const date = new Date(year, month - 1);
    return date.toLocaleDateString('pt-BR', {
        year: 'numeric',
        month: 'long'
    });
}

// Formata "YYYY-MM-DD" -> "DD/MM/AAAA". Retorna '-' para qualquer valor ausente ou
// mal formado (nunca usa new Date()/toLocaleDateString aqui, então nunca pode
// exibir o texto "Invalid Date" nem sofrer deslocamento de fuso horário).
function formatDate(dateString) {
    if (!dateString || typeof dateString !== 'string') return '-';
    const datePart = dateString.split('T')[0]; // remove eventual componente de hora
    const parts = datePart.split('-');
    if (parts.length !== 3) return '-';
    const [year, month, day] = parts;
    if (!/^\d{4}$/.test(year) || !/^\d{1,2}$/.test(month) || !/^\d{1,2}$/.test(day)) return '-';
    return `${day.padStart(2, '0')}/${month.padStart(2, '0')}/${year}`;
}

// Data de hoje no formato "YYYY-MM-DD" usando o horário LOCAL do navegador
// (nunca usar toISOString() aqui, pois ele converte para UTC e pode voltar
// um dia para trás em fusos como o do Brasil, dependendo da hora do dia).
function todayLocalISODate() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

function closeAllModals() {
    document.querySelectorAll('.modal').forEach(modal => {
        modal.style.display = 'none';
    });
}

// Auth Functions
function logout() {
    // Parar o keep-alive antes de fazer logout
    keepAliveManager.stop();

    localStorage.removeItem('token');
    localStorage.removeItem('user');
    window.location.href = '/login.html';
}

// =====================================================
// TRANSFERÊNCIA ENTRE CONTAS
// =====================================================

let transfers = [];

async function loadTransfers() {
    try {
        const data = await apiCall('/api/transfers');
        transfers = data.transfers || [];
    } catch (error) {
        console.error('Erro ao carregar transferências:', error);
        transfers = [];
    }
}

function openTransferModal() {
    const modal = document.getElementById('transferModal');
    const fromSelect = document.getElementById('transferFrom');
    const toSelect = document.getElementById('transferTo');
    const dateInput = document.getElementById('transferDate');
    const descInput = document.getElementById('transferDescription');
    const amountInput = document.getElementById('transferAmount');
    const balanceInfo = document.getElementById('transferBalanceInfo');

    // Limpar campos
    fromSelect.innerHTML = '<option value="">Selecione a conta de origem</option>';
    toSelect.innerHTML = '<option value="">Selecione a conta de destino</option>';
    amountInput.value = '';
    descInput.value = '';
    balanceInfo.style.display = 'none';

    // Data padrão: mês atual
    const now = new Date();
    dateInput.value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;

    // Preencher selects com contas disponíveis
    const typeLabels = {
        'corrente': 'Conta Corrente',
        'poupanca': 'Poupança',
        'cartao': 'Cartão de Crédito',
        'investimento': 'Investimento'
    };

    accounts.forEach(account => {
        const label = `${account.name} (${typeLabels[account.type] || account.type}) — R$ ${formatCurrency(account.balance || 0)}`;
        const optFrom = new Option(label, account._id);
        const optTo = new Option(label, account._id);
        fromSelect.appendChild(optFrom);
        toSelect.appendChild(optTo);
    });

    // Mostrar saldo ao selecionar conta origem
    fromSelect.onchange = function () {
        const selected = accounts.find(a => a._id === this.value);
        if (selected) {
            balanceInfo.style.display = 'block';
            const isCreditCard = selected.type === 'cartao';
            balanceInfo.innerHTML = `
                <span class="transfer-balance-label">
                    ${isCreditCard ? 'Limite disponível:' : 'Saldo disponível:'}
                    <strong>R$ ${formatCurrency(selected.balance || 0)}</strong>
                </span>
            `;
        } else {
            balanceInfo.style.display = 'none';
        }
    };

    modal.style.display = 'flex';
}

function closeTransferModal() {
    document.getElementById('transferModal').style.display = 'none';
    document.getElementById('transferForm').reset();
    document.getElementById('transferBalanceInfo').style.display = 'none';
}

async function submitTransfer(e) {
    e.preventDefault();

    const fromId = document.getElementById('transferFrom').value;
    const toId = document.getElementById('transferTo').value;
    const amount = parseFloat(document.getElementById('transferAmount').value);
    const date = document.getElementById('transferDate').value;
    const description = document.getElementById('transferDescription').value || 'Transferência entre contas';

    if (!fromId || !toId) {
        showNotification('Selecione as contas de origem e destino.', 'error');
        return;
    }
    if (fromId === toId) {
        showNotification('As contas de origem e destino não podem ser iguais.', 'error');
        return;
    }
    if (!amount || amount <= 0) {
        showNotification('Informe um valor válido para a transferência.', 'error');
        return;
    }

    try {
        const result = await apiCall('/api/transfers', {
            method: 'POST',
            body: JSON.stringify({ from_account_id: fromId, to_account_id: toId, amount, date, description })
        });

        // Atualizar saldos diretamente no array local antes do re-fetch (evita delay visual)
        if (result.new_from_balance !== undefined && result.new_from_balance !== null) {
            const fromAcc = accounts.find(a => a._id === result.from_account_id);
            if (fromAcc) fromAcc.balance = result.new_from_balance;
        }
        if (result.new_to_balance !== undefined && result.new_to_balance !== null) {
            const toAcc = accounts.find(a => a._id === result.to_account_id);
            if (toAcc) toAcc.balance = result.new_to_balance;
        }

        // Atualizar a tela imediatamente com os dados locais
        displayAccounts();
        updateAccountSelects();

        showNotification(result.message || 'Transferência realizada!', 'success');
        closeTransferModal();

        await loadAccounts();
        updateOverview();
    } catch (error) {
        showNotification(error.message || 'Erro ao realizar transferência.', 'error');
    }
}

async function openTransferHistoryModal() {
    await loadTransfers();

    const modal = document.getElementById('transferHistoryModal');
    const list = document.getElementById('transferHistoryList');

    if (transfers.length === 0) {
        list.innerHTML = '<p style="text-align:center; color: var(--text-secondary); padding: 2rem;">Nenhuma transferência registrada.</p>';
    } else {
        list.innerHTML = transfers.map(t => `
            <div class="transfer-history-item">
                <div class="transfer-history-info">
                    <div class="transfer-history-accounts">
                        <span class="transfer-from">${escapeHtml(t.from_account_name || 'Conta')}</span>
                        <span class="transfer-arrow">→</span>
                        <span class="transfer-to">${escapeHtml(t.to_account_name || 'Conta')}</span>
                    </div>
                    <div class="transfer-history-details">
                        <span class="transfer-description">${escapeHtml(t.description || 'Transferência')}</span>
                        <span class="transfer-date">${escapeHtml(t.date)}</span>
                    </div>
                </div>
                <div class="transfer-history-right">
                    <span class="transfer-amount">R$ ${formatCurrency(t.amount)}</span>
                    ${t.bank_pair || t.bank_ref ? '<small>Meu Pluggy</small>' : `<button onclick="deleteTransfer('${t._id}')" class="btn-danger" title="Estornar transferência" style="padding: 0.3rem 0.6rem; font-size: 0.75rem;">
                        ${fluxIcon('undo')} Estornar
                    </button>`}
                </div>
            </div>
        `).join('');
    }

    modal.style.display = 'flex';
}

function closeTransferHistoryModal() {
    document.getElementById('transferHistoryModal').style.display = 'none';
}

async function deleteTransfer(transferId) {
    if (!confirm('Deseja estornar esta transferência? Os saldos das contas serão revertidos.')) return;

    try {
        const result = await apiCall(`/api/transfers/${transferId}`, { method: 'DELETE' });
        showNotification(result.message || 'Transferência estornada!', 'success');
        // Re-fetch completo após estorno para garantir saldos corretos
        await loadAccounts();
        displayAccounts();
        updateAccountSelects();
        // Reabrir o histórico já atualizado
        await openTransferHistoryModal();
    } catch (error) {
        showNotification(error.message || 'Erro ao estornar transferência.', 'error');
    }
}

// Registrar event listener do form de transferência
document.addEventListener('DOMContentLoaded', function () {
    const transferForm = document.getElementById('transferForm');
    if (transferForm) {
        transferForm.addEventListener('submit', submitTransfer);
    }
});
