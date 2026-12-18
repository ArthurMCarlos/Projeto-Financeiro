// Goals management functionality
// Nota: a variável `goals` é declarada em dashboard.js e compartilhada entre os arquivos.

// Initialize goals functionality — chamado por initializeEventListeners no dashboard.js
async function initializeGoals() {
    await loadGoals();
    // Não chama initializeGoalEventListeners aqui — já é chamado pelo dashboard.js
}

function initializeGoalEventListeners() {
    const addBtn = document.getElementById('addGoalBtn');
    if (addBtn) addBtn.addEventListener('click', () => openGoalModal());

    const statusFilter = document.getElementById('goalStatusFilter');
    if (statusFilter) statusFilter.addEventListener('change', filterGoals);

    const typeFilter = document.getElementById('goalTypeFilter');
    if (typeFilter) typeFilter.addEventListener('change', filterGoals);

    const form = document.getElementById('goalForm');
    if (form) form.addEventListener('submit', saveGoal);

    document.getElementById('goalAutomatic').addEventListener('change', syncGoalMode);
    const goalTypeSelect = document.getElementById('goalType');
    if (goalTypeSelect) goalTypeSelect.addEventListener('change', handleGoalTypeChange);
}

// API Functions for Goals
async function loadGoals() {
    try {
        const data = await apiCall('/api/goals');
        goals = data.goals || [];
        filterGoals();
        checkGoalAlerts();
    } catch (error) {
        console.error('Erro ao carregar metas:', error);
    }
}

async function saveGoal(event) {
    event.preventDefault();

    const goalId = document.getElementById('goalId').value;

    const goalData = {
        name:           document.getElementById('goalTitle').value.trim(),
        description:    document.getElementById('goalDescription').value.trim(),
        automatic:      document.getElementById('goalAutomatic').checked,
        goal_type:      document.getElementById('goalType').value,
        target_amount:  parseFloat(document.getElementById('goalTargetAmount').value),
        current_amount: document.getElementById('goalAutomatic').checked ? 0 : parseFloat(document.getElementById('goalCurrentAmount').value) || 0,
        deadline:       document.getElementById('goalTargetDate').value,
        category_id:    document.getElementById('goalCategory').value || null
    };

    try {
        if (goalId) {
            if (goalData.automatic) delete goalData.current_amount;
            await apiCall(`/api/goals/${goalId}`, { method: 'PUT', body: JSON.stringify(goalData) });
        } else {
            await apiCall('/api/goals', { method: 'POST', body: JSON.stringify(goalData) });
        }
        closeGoalModal();
        await loadGoals();
        showToast('Meta salva com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao salvar meta:', error);
        showToast('Erro ao salvar meta', 'error');
    }
}

async function deleteGoal(goalId) {
    if (!confirm('Tem certeza que deseja excluir esta meta?')) {
        return;
    }

    try {
        await apiCall(`/api/goals/${goalId}`, {
            method: 'DELETE'
        });
        
        await loadGoals();
        showToast('Meta excluída com sucesso!', 'success');
    } catch (error) {
        console.error('Erro ao excluir meta:', error);
        showToast('Erro ao excluir meta', 'error');
    }
}

async function updateGoalProgress(goalId, newAmount) {
    try {
        await apiCall(`/api/goals/${goalId}`, {
            method: 'PUT',
            body: JSON.stringify({ current_amount: newAmount })
        });
        
        await loadGoals();
        showToast('Progresso atualizado!', 'success');
    } catch (error) {
        console.error('Erro ao atualizar progresso:', error);
        showToast('Erro ao atualizar progresso', 'error');
    }
}

async function toggleGoalStatus(goalId, newStatus) {
    try {
        await apiCall(`/api/goals/${goalId}`, {
            method: 'PUT',
            body: JSON.stringify({ status: newStatus })
        });
        
        await loadGoals();
        showToast('Status da meta atualizado!', 'success');
    } catch (error) {
        console.error('Erro ao atualizar status:', error);
        showToast('Erro ao atualizar status', 'error');
    }
}

// Display Functions
function displayGoals(filteredGoals = goals) {
    const container = document.getElementById('goalsContainer');
    if (!container) return;

    if (filteredGoals.length === 0) {
        container.innerHTML = `
            <div class="text-center" style="grid-column: 1 / -1; padding: 3rem;">
                <h3 style="color: var(--text-secondary); margin-bottom: 1rem;">Nenhuma meta encontrada</h3>
                <p style="color: var(--text-secondary); margin-bottom: 2rem;">Comece criando sua primeira meta financeira!</p>
                <button onclick="openGoalModal()" class="btn-primary">+ Criar Meta</button>
            </div>
        `;
        return;
    }

    container.innerHTML = filteredGoals.map(goal => createGoalCard(goal)).join('');
}

function createGoalCard(goal) {
    const progress = calculateProgress(goal);
    const daysRemaining = calculateDaysRemaining(goal.deadline || goal.target_date);
    const isOverdue = daysRemaining < 0;
    const isNearDeadline = daysRemaining <= 7 && daysRemaining >= 0;
    const goalName = goal.name || goal.title || 'Meta';
    const statusClass = goal.status === 'ativa' ? 'active' : goal.status === 'concluida' ? 'completed' : 'paused';

    return `
        <div class="goal-card">
            <div class="goal-header">
                <div>
                    <h3 class="goal-title">${escapeHtml(goalName)}</h3>
                    <span class="goal-type">${getGoalTypeLabel(goal.goal_type)}${goal.automatic ? ' · Automático mensal' : ''}</span>
                </div>
                <span class="goal-status ${statusClass}">${getStatusLabel(goal.status)}</span>
            </div>

            ${goal.description ? `<p class="goal-description">${escapeHtml(goal.description)}</p>` : ''}

            <div class="goal-progress">
                <div class="goal-amounts">
                    <span class="goal-current">R$ ${formatCurrency(goal.current_amount || 0)}</span>
                    <span class="goal-target">/ R$ ${formatCurrency(goal.target_amount)}</span>
                </div>
                <div class="progress-bar">
                    <div class="progress-fill" style="width: ${Math.max(0, Math.min(progress, 100))}%"></div>
                </div>
                <div class="progress-percentage">${progress.toFixed(1)}% ${goal.goal_type === 'expense_limit' ? 'utilizado' : 'concluído'}</div>
            </div>

            <div class="goal-date">
                <span class="goal-date-label">Data alvo:</span>
                <span class="goal-date-value ${isOverdue ? 'text-danger' : isNearDeadline ? 'text-warning' : ''}">
                    ${formatDate(goal.deadline || goal.target_date)}
                    ${isOverdue ? '(Vencida)' : isNearDeadline ? `(${daysRemaining} dias)` : ''}
                </span>
            </div>

                <div class="goal-actions">
                    <button onclick="editGoal('${goal._id}')" class="btn-secondary btn-sm">Editar</button>
                    ${goal.automatic ? '' : `<button onclick="updateProgress('${goal._id}')" class="btn-primary btn-sm">Atualizar</button>`}
                    ${goal.status === 'ativa' ?
                        `<button onclick="toggleGoalStatus('${goal._id}', 'concluida')" class="btn-secondary btn-sm">Concluir</button>` :
                        `<button onclick="toggleGoalStatus('${goal._id}', 'ativa')" class="btn-secondary btn-sm">Reativar</button>`
                    }
                    <button onclick="deleteGoal('${goal._id}')" class="btn-danger btn-sm">Excluir</button>
                </div>
        </div>
    `;
}

// Helper Functions
function calculateProgress(goal) {
    return goal.target_amount > 0 ? (goal.current_amount || 0) / goal.target_amount * 100 : 0;
}

function calculateDaysRemaining(targetDate) {
    if (!targetDate) return Infinity;
    const today = new Date(todayLocalISODate());
    const target = new Date(targetDate.slice(0, 10));
    const diffTime = target - today;
    return Math.ceil(diffTime / (1000 * 60 * 60 * 24));
}

function getGoalTypeLabel(type) {
    const labels = {
        'savings': 'Economia',
        'expense_limit': 'Limite de Gastos',
        'income': 'Receita'
    };
    return labels[type] || 'Economia';
}

function getStatusLabel(status) {
    const labels = {
        'ativa': 'Ativa',
        'concluida': 'Concluída',
        'pausada': 'Pausada'
    };
    return labels[status] || 'Ativa';
}

// Formata "YYYY-MM-DD" -> "DD/MM/AAAA" sem usar new Date()/toLocaleDateString,
// evitando o deslocamento de fuso horário (ex: exibir um dia antes do real).
// Mantido idêntico ao formatDate de dashboard.js para os dois nunca conflitarem.
function formatDate(dateString) {
    if (!dateString || typeof dateString !== 'string') return '-';
    const datePart = dateString.split('T')[0];
    const parts = datePart.split('-');
    if (parts.length !== 3) return '-';
    const [year, month, day] = parts;
    if (!/^\d{4}$/.test(year) || !/^\d{1,2}$/.test(month) || !/^\d{1,2}$/.test(day)) return '-';
    return `${day.padStart(2, '0')}/${month.padStart(2, '0')}/${year}`;
}

// Modal Functions
function syncGoalMode() {
    const automatic = document.getElementById('goalAutomatic').checked;
    const amount = document.getElementById('goalCurrentAmount');
    amount.disabled = automatic;
    amount.closest('.form-group').hidden = automatic;
    if (!automatic && Number(amount.value) < 0) amount.value = 0;
}

function openGoalModal() {
    // Clear form
    document.getElementById('goalForm').reset();
    document.getElementById('goalId').value = '';
    document.getElementById('goalModalTitle').textContent = 'Nova Meta';
    
    // Define a data mínima como hoje
    const today = todayLocalISODate();
    document.getElementById('goalTargetDate').min = today;
    
    // Update category select
    updateGoalCategorySelect();
    handleGoalTypeChange();
    syncGoalMode();
    
    document.getElementById('goalModal').style.display = 'block';
}

function closeGoalModal() {
    document.getElementById('goalModal').style.display = 'none';
}

function editGoal(goalId) {
    const goal = goals.find(g => g._id === goalId);
    
    if (!goal) {
        showToast('Meta não encontrada', 'error');
        return;
    }

    updateGoalCategorySelect();
    document.getElementById('goalTargetDate').removeAttribute('min');
    document.getElementById('goalAutomatic').checked = Boolean(goal.automatic);
    document.getElementById('goalId').value = goal._id;
    document.getElementById('goalTitle').value = goal.name || goal.title || '';
    document.getElementById('goalDescription').value = goal.description || '';
    document.getElementById('goalType').value = goal.goal_type || 'savings';
    document.getElementById('goalTargetAmount').value = goal.target_amount;
    document.getElementById('goalCurrentAmount').value = goal.current_amount || 0;
    document.getElementById('goalTargetDate').value = goal.deadline || goal.target_date || '';
    document.getElementById('goalCategory').value = goal.category_id || '';
    
    handleGoalTypeChange();
    syncGoalMode();
    document.getElementById('goalModalTitle').textContent = 'Editar Meta';
    document.getElementById('goalModal').style.display = 'block';
}

function updateProgress(goalId) {
    const goal = goals.find(g => g._id === goalId);
    if (!goal) return;

    const newAmount = prompt(
        `Atualizar progresso da meta "${escapeHtml(goal.name || goal.title)}":\nValor atual: R$ ${formatCurrency(goal.current_amount || 0)}\nNovo valor:`,
        goal.current_amount || 0
    );

    if (newAmount !== null && !isNaN(newAmount)) {
        updateGoalProgress(goalId, parseFloat(newAmount));
    }
}

function updateGoalCategorySelect() {
    const select = document.getElementById('goalCategory');
    if (!select) return;
    select.innerHTML = '<option value="">Sem categoria</option>';
    if (typeof categories !== 'undefined') {
        categories.forEach(category => {
            const option = new Option(category.name, category._id);
            select.add(option);
        });
    }
}

function handleGoalTypeChange() {
    const goalType = document.getElementById('goalType');
    const categoryGroup = document.getElementById('goalCategoryGroup');
    if (!goalType || !categoryGroup) return;

    if (goalType.value === 'expense_limit') {
        categoryGroup.style.display = 'block';
    } else {
        categoryGroup.style.display = 'none';
        const cat = document.getElementById('goalCategory');
        if (cat) cat.value = '';
    }
}

// Filter Functions
function filterGoals() {
    const statusFilter = document.getElementById('goalStatusFilter').value;
    const typeFilter = document.getElementById('goalTypeFilter').value;

    let filtered = goals.filter(goal => {
        const matchesStatus = !statusFilter || goal.status === statusFilter;
        const matchesType = !typeFilter || (goal.goal_type || 'savings') === typeFilter;
        
        return matchesStatus && matchesType;
    });

    displayGoals(filtered);
}

// Alert Functions
function checkGoalAlerts() {
    const alertContainer = document.getElementById('goalAlerts');
    if (!alertContainer) return;
    let alerts = [];

    goals.forEach(goal => {
        if (goal.status !== 'ativa') return;

        const progress = calculateProgress(goal);
        const daysRemaining = calculateDaysRemaining(goal.deadline || goal.target_date);

        if (goal.goal_type === 'expense_limit' && progress >= 90) {
            alerts.push({ type: 'warning', icon: fluxIcon('warn'),
                message: `Você utilizou ${progress.toFixed(1)}% do limite de "${escapeHtml(goal.name)}".` });
        } else if (progress >= 100) {
            alerts.push({ type: 'success', icon: fluxIcon('check'), message: `Parabéns! Você atingiu a meta "${escapeHtml(goal.name)}"!` });
        } else if (progress >= 90) {
            alerts.push({ type: 'warning', icon: fluxIcon('trend'), message: `Quase lá! Meta "${escapeHtml(goal.name)}" está ${progress.toFixed(1)}% concluída.` });
        } else if (daysRemaining < 0) {
            alerts.push({ type: 'warning', icon: fluxIcon('calendar'), message: `A meta "${escapeHtml(goal.name)}" está vencida há ${Math.abs(daysRemaining)} dias.` });
        } else if (daysRemaining <= 7) {
            alerts.push({ type: 'warning', icon: fluxIcon('warn'), message: `A meta "${escapeHtml(goal.name)}" vence em ${daysRemaining} dias.` });
        }
    });

    alertContainer.innerHTML = alerts.map(alert => `
        <div class="goal-alert ${alert.type}">
            <span class="goal-alert-icon">${alert.icon}</span>
            <span class="goal-alert-text">${alert.message}</span>
        </div>
    `).join('');
}

// NOTE: showNotification é definida em dashboard.js (como sinônimo do
// sistema de toast estilizado via dashboard.css). Havia uma segunda
// definição aqui, nunca usada dentro deste arquivo, que só sobrescrevia
// silenciosamente a versão certa por ser carregada depois — removida.
