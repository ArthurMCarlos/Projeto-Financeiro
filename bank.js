// Meu Pluggy: apenas dados do Fluxy e referências opacas chegam ao navegador.
const bankPanel = (() => {
    const panel = document.getElementById('bankPanel');
    const dialog = document.getElementById('bankDialog');
    let state = { mode: 'off' };
    let busy = false;
    let feedback = '';

    const post = (action, fields = {}) => apiCall('/api/bank', {
        method: 'POST', body: JSON.stringify({action, ...fields})
    });
    const money = value => 'R$ ' + formatCurrency(value);
    const when = iso => new Date(iso).toLocaleString('pt-BR', {dateStyle:'short', timeStyle:'short'});
    const demo = () => state.mode === 'demo';
    let checking = false;
    let checkWarning = '';
    const age = iso => iso ? Date.now() - Date.parse(iso) : Infinity;

    function health() {
        if (state.mode !== 'live' || !state.count) return '';
        const banks = state.institutions || [];
        const pending = banks.flatMap(b => (b.pending || []).map(p => ({...p,account:b.name})));
        return `<div class="bank-health">${banks.map(b => {
            const status = b.status === 'UPDATING' ? 'Em atualização' :
                b.status === 'PARTIAL_SUCCESS' ? 'Dados parciais' :
                b.status && b.status !== 'UPDATED' ? 'Conferir conexão' :
                !b.source ? 'Data indisponível' : age(b.source) > 24*3600000 ? 'Dados há mais de 24 h' :
                age(b.checked) > 6*3600000 ? 'Verificação atrasada' : 'Em dia';
            return `<article><strong>${escapeHtml(b.name)}</strong>
                <small class="${status==='Em dia'?'healthy':''}">${status}</small>
                <dl>${[['Meu Pluggy',b.source],['Extrato no Fluxy',b.synced],['Verificação',b.checked]].map(([label,t]) =>
                    `<div><dt>${label}</dt><dd>${t ? when(t) : '—'}</dd></div>`).join('')}</dl></article>`;
        }).join('')}</div>
        <p role="status">${checking?'Verificando novas movimentações…':escapeHtml(checkWarning) ||
            'O Meu Pluggy atualiza os bancos diariamente. Sincronizar agora consulta o último extrato disponível.'}</p>
        ${pending.length?`<details class="bank-recurring" open><summary>Movimentações pendentes (${pending.length})</summary>
            <p>Aguardando confirmação do banco. Fora dos totais de receitas e despesas.</p>
            <ul>${pending.map(p=>`<li>${fluxIcon('calendar')}<div><strong>${escapeHtml(p.name)}</strong>
            <small>${escapeHtml(p.account)} · ${formatDate(p.day)}</small></div>
            <strong>${p.value<0?'−':'+'} ${money(Math.abs(p.value))}</strong></li>`).join('')}</ul></details>`:''}`;
    }

    async function check() {
        if (busy || checking || !accounts.some(a=>a.bank_active && a.bank_mode==='live')) return;
        checking = true;
        checkWarning = '';
        if (state.mode==='live') render();
        try {
            const before = accounts.filter(a=>a.bank_active).map(a=>a.bank_sync || '').sort()[0];
            const result = await post('check');
            await load();
            if (result?.refreshed || (state.last && before !== state.last)) await loadAllData();
        } catch (error) {
            checkWarning = error.message || 'Não foi possível verificar as contas.';
            await load();
        } finally {
            checking = false;
            render();
        }
    }

    function badge(account) {
        if (account.type === 'cartao' && account.card_preview_key) {
            return '<small class="bank-caption">Meu Pluggy · ' +
                (account.hybrid_limit_at ? 'Limite sincronizado' : 'Revisão de compras') + '</small>';
        }
        if (!account.bank_key) return '<small class="bank-caption">Manual</small>';
        const source = account.bank_mode === 'demo' ? 'Simulação' : 'Meu Pluggy';
        if (!account.bank_active || state.mode !== account.bank_mode) {
            return '<small class="bank-caption">' + source + ' · Sem sincronização</small>';
        }
        return `<div class="bank-caption">${fluxIcon('check')} ${source} · Conectada
            <button type="button" data-unlink="${escapeHtml(account.bank_key)}">Desconectar</button></div>`;
    }

    function render() {
        panel.hidden = state.mode === 'off';
        if (panel.hidden) return;
        const info = state.mode === 'preview' ? 'Somente consulta de saldos. Importação desativada.' : state.count ? (state.count === 1 ? '1 conta conectada' : state.count + ' contas conectadas')
            : 'Traga saldos e lançamentos dos últimos 90 dias';
        const recurring = (state.recurring || []).map(row => {
            const account = accounts.find(a => a._id === row.account);
            return `<li>${fluxIcon(row.fixed ? 'calendar' : 'trend')}
                <div><strong>${escapeHtml(row.name)}</strong>
                <small>${row.fixed ? 'Possível assinatura' : 'Gasto recorrente'} · ${escapeHtml(account?.name)}</small></div>
                <strong>${money(row.amount)}</strong></li>`;
        }).join('');
        panel.innerHTML = `<div class="bank-strip">
            <div class="bank-brand"><span>${fluxIcon('card')}</span><div><h3>Meu Pluggy
            ${demo() ? '<small>Simulação</small>' : ''}</h3>
            <p>${info}</p></div></div>
            <div class="bank-buttons">
            ${state.mode === 'live' && state.count ? '<button class="btn-primary" data-bank="hybrid">Central de revisão · 90 dias</button>' : ''}
            ${state.mode === 'live' ? '<button type="button" class="btn-secondary" data-bank="cards">' + fluxIcon('card') + ' Conciliar cartões</button>' : ''}
            ${state.count ? `<button class="btn-secondary" data-bank="sync" ${checking?'disabled':''}>Sincronizar agora</button>` : ''}
            <button class="btn-primary" data-bank="preview">+ Conectar banco</button></div></div>
            ${health()}
            ${feedback ? '<p role="status" class="bank-feedback">' + escapeHtml(feedback) + '</p>' : ''}
            ${state.pairs?.length ? `<details class="bank-recurring" id="bankMatches"><summary>Comparar com despesas manuais (${state.pairs.length} pares)</summary>
                <p>Mesmo valor em até sete dias. Vincule apenas se for a mesma compra. O relatório mantém a despesa manual e o extrato original fica preservado.</p>
                <ul>${state.pairs.map((r,i) => `<li><div><strong>${money(r.value)} · ${escapeHtml(r.label)}</strong>
                <small>Manual · ${escapeHtml(r.recorded)} · ${escapeHtml(r.target)}</small>
                <small>${escapeHtml(r.title)} · ${escapeHtml(r.day)} · ${escapeHtml(r.source)}</small>
                <button class="btn-secondary btn-sm" data-bank="match" data-index="${i}">${r.linked ? 'Desfazer vínculo' : 'Vincular despesa'}</button>
                </div></li>`).join('')}</ul></details>` : ''}
            ${state.pending_transfers?.length ? `<details class="bank-recurring"><summary>Transferências a verificar (${state.pending_transfers.length})</summary>
                <p>Sem par confirmado. Estes valores continuam nos totais de receitas ou despesas.</p>
                <ul>${state.pending_transfers.map(r => `<li><div><strong>${escapeHtml(r.account)}</strong>
                <small>${escapeHtml(r.day)} · ${r.value > 0 ? 'Entrada' : 'Saída'}</small></div><strong>${money(Math.abs(r.value))}</strong></li>`).join('')}</ul></details>` : ''}
            ${state.matched_bills?.length ? `<details class="bank-recurring"><summary>Faturas já registradas manualmente (${state.matched_bills.length})</summary>
                <p>O extrato mantém o pagamento. Somente a despesa manual entra nos relatórios.</p>
                <ul>${state.matched_bills.map(r => `<li><div><strong>${escapeHtml(r.name)}</strong>
                <small>${escapeHtml(r.day)}</small></div><strong>${money(r.value)}</strong></li>`).join('')}</ul></details>` : ''}
            ${state.review?.length ? `<details class="bank-recurring"><summary>Possíveis duplicatas não importadas (${state.review.length})</summary>
                <p>Confira os lançamentos manuais de mesmo valor em até dois dias. Para conciliar, ajuste a descrição e a data na conta correspondente e sincronize novamente.</p>
                <ul>${state.review.map(r => `<li><div><strong>${escapeHtml(r.name)}</strong>
                <small>${escapeHtml(r.account)} · ${escapeHtml(r.day)}</small></div><strong>${money(r.value)}</strong></li>`).join('')}</ul></details>` : ''}
            ${recurring ? '<details class="bank-recurring" open><summary>Assinaturas e recorrências (' + state.recurring.length +
                ')</summary><p>Estimativas com base em três cobranças mensais. Valores da última cobrança.</p><ul>' +
                recurring + '</ul></details>' : ''}`;
    }

    async function load() {
        try {
            state = await apiCall('/api/bank') || {mode:'off'};
            render();
            displayAccounts();
        } catch (error) {
            if (state.mode !== 'off') showNotification(error.message, 'error');
        }
    }

    const draftKey = () => 'fluxy.bankPlan.' + JSON.parse(localStorage.getItem('user')).id;
    function preview(rows) {
        const options = accounts.filter(a => !a.bank_key && ['corrente','poupanca'].includes(a.type))
            .map(a => `<option value="${escapeHtml(a._id)}">Vincular a ${escapeHtml(a.name)}</option>`).join('');
        const list = rows.filter(r => !r.active).map(row => `
            <div class="bank-option">
                <label><input type="checkbox" value="${escapeHtml(row.key)}">
                    <strong>${escapeHtml(row.name)}</strong> <span>${money(row.balance)}</span></label>
                ${row.linked ? '<small>Reconectar à conta anterior</small>' :
                    '<select class="input" aria-label="Conta de destino" disabled><option value="">Criar conta no Fluxy</option>' + options + '</select>'}
            </div>`).join('');
        if (state.mode === 'preview') {
            dialog.innerHTML = `<h2 id="bankTitle">Preparar vínculos</h2>
                <p>Marque uma conta para escolher uma conta corrente ou poupança do Fluxy. Cartões e investimentos ficam separados.</p>
                ${list || '<p>Nenhuma conta disponível.</p>'}
                <p>O rascunho fica neste navegador. Nenhum saldo será alterado e nenhum lançamento será importado.</p>
                <p role="alert"></p>
                <div class="bank-buttons"><button class="btn-secondary" data-bank="cancel">Cancelar</button>
                <button class="btn-primary" data-bank="draft">Salvar rascunho</button></div>`;
        } else dialog.innerHTML = `<h2 id="bankTitle">Conectar banco</h2>
            <p>${demo() ? 'Simulação local com valores fictícios. Nenhum banco real será consultado.' :
                'Somente leitura. Gerencie as autorizações no <a href="https://meu.pluggy.ai/" target="_blank" rel="noopener noreferrer">Meu Pluggy</a>.'}</p>
            ${list || '<p>Nenhuma outra conta bancária em reais disponível.</p>'}
            ${list ? '<p>O saldo do banco substituirá o saldo local a cada sincronização. Lançamentos iguais serão conciliados. Confira possíveis diferenças de descrição ou data.</p>' : ''}
            ${!demo() && list ? '<p>O servidor consultará os dados disponíveis a cada seis horas enquanto estiver ativo.</p>' : ''}
            <p role="alert"></p>
            <div class="bank-buttons"><button class="btn-secondary" data-bank="cancel">Cancelar</button>
            ${list ? '<button class="btn-primary" data-bank="connect" disabled>Conectar e importar</button>' : ''}</div>`;
        if (!demo()) {
            let draft = {};
            try { draft = JSON.parse(localStorage.getItem(draftKey())) || {}; } catch {}
            for (const input of dialog.querySelectorAll('input')) {
                const select = input.closest('.bank-option').querySelector('select');
                if (!select || !Object.hasOwn(draft, input.value)) continue;
                const id = draft[input.value];
                if (![...select.options].some(o => o.value === id)) continue;
                input.checked = true;
                select.value = id;
            }
        }
        updateSelection();
        dialog.showModal();
    }

    function updateSelection() {
        const ids = [];
        dialog.querySelectorAll('.bank-option').forEach(el => {
            const select = el.querySelector('select');
            if (!select) return;
            select.disabled = !el.querySelector('input').checked;
            if (!select.disabled && select.value) ids.push(select.value);
        });
        const duplicate = new Set(ids).size !== ids.length;
        dialog.querySelector('[role=alert]').textContent = duplicate ? 'Escolha uma conta do Fluxy diferente para cada banco.' : '';
        const submit = dialog.querySelector('[data-bank="connect"],[data-bank="draft"]');
        if (submit) submit.disabled = duplicate || (submit.dataset.bank === 'connect' && !dialog.querySelector('input:checked'));
    }
    dialog.addEventListener('change', updateSelection);

    async function run(button, action, payload) {
        if (busy) return;
        busy = true;
        const label = button.textContent;
        button.disabled = true;
        button.textContent = 'Aguarde…';
        try {
            const data = await post(action, payload);
            if (action === 'sync') checkWarning = '';
            if (action === 'preview') return preview(data.accounts);
            if (dialog.open) dialog.close();
            feedback = action === 'match' ? (data.linked ? 'Despesa vinculada. Somente o registro manual entra nos totais.' : 'Vínculo desfeito.') :
                action === 'disconnect' ? 'Sincronização interrompida. O histórico foi mantido.' :
                `Importados: ${data.imported} · Conciliados: ${data.reconciled} · Atualizados: ${data.updated} · Transferências próprias: ${data.transfers}` +
                (data.unpaired ? ` · Movimentações próprias sem par: ${data.unpaired} (fora das receitas e despesas)` : '');
            await loadAllData();
            await load();
            if (action === 'match') {
                const details = panel.querySelector('#bankMatches');
                if (details) details.open = true;
            }
        } catch (error) {
            if (dialog.open) dialog.querySelector('[role=alert]').textContent = error.message;
            else showNotification(error.message, 'error');
        } finally {
            busy = false;
            button.disabled = false;
            button.textContent = label;
        }
    }

    document.getElementById('accounts-page').addEventListener('click', event => {
        const button = event.target.closest('[data-bank],[data-unlink]');
        if (!button || busy) return;
        if (button.dataset.bank === 'cards') return cardCenter.open();
        if (button.dataset.bank === 'hybrid') return hybridCenter.open();
        if (button.dataset.unlink) {
            if (confirm('Parar de sincronizar esta conta? O histórico será mantido. Para revogar o consentimento, use o Meu Pluggy ou o app do banco.')) {
                run(button, 'disconnect', {key:button.dataset.unlink});
            }
            return;
        }
        const action = button.dataset.bank;
        if (action === 'match') {
            const pair = state.pairs[Number(button.dataset.index)];
            return run(button, action, {bank:pair.bank, manual:pair.linked ? null : pair.manual});
        }
        if (action === 'cancel') return dialog.close();
        const selected = {};
        if (action === 'connect' || action === 'draft') {
            dialog.querySelectorAll('input:checked').forEach(input => {
                selected[input.value] = input.closest('.bank-option').querySelector('select')?.value || '';
            });
        }
        if (action === 'draft') {
            try { localStorage.setItem(draftKey(), JSON.stringify(selected)); }
            catch { dialog.querySelector('[role=alert]').textContent = 'Não foi possível salvar neste navegador.'; return; }
            dialog.close();
            showNotification('Rascunho salvo neste navegador. Nenhuma conta foi alterada.', 'success');
            return;
        }
        run(button, action, {accounts:selected});
    });
    return {load, badge, check};
})();
