const hybridCenter = (() => {
    const dialog = document.getElementById('hybridCenter');
    const esc = value => escapeHtml(String(value ?? ''));
    const cash = value => value == null ? '—' : (value < 0 ? '−' : '') + 'R$ ' + formatCurrency(Math.abs(value));
    const localized = value => String(value ?? '')
        .replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3/$2/$1')
        .replace(/R\$ (\d+\.\d{2})\b/g, (_, amount) => cash(Number(amount)));
    const date = value => esc(value.split('-').reverse().join('/'));
    const call = body => apiCall('/api/bank/hybrid', {method:'POST', body:JSON.stringify(body)});
    const get = selector => dialog.querySelector(selector);
    const options = (values, selected) => Object.entries(values).map(([key,label]) =>
        `<option value="${esc(key)}" ${key === selected ? 'selected' : ''}>${esc(localized(label))}</option>`).join('');
    let plan, busy = false, draft = new Map(), simulated = false;
    function compare(projected) {
        get('#hyTotals').innerHTML = ['Receitas','Despesas','Resultado'].map((label,i)=>{
            const key = ['income','expense','net'][i];
            return `<div><small>${label}</small><strong>${cash(projected[key])}</strong>
                <span>Atual · ${cash(plan.current[key])}</span></div>`;
        }).join('');
        get('[data-apply]').disabled = !simulated || !plan.enabled || !!plan.issues.length;
    }
    const header = `<header><div><small>MEU PLUGGY · 90 DIAS</small><h2 id="hyTitle">Central de revisão</h2></div>
        <button class="btn-icon" aria-label="Fechar" data-close>×</button></header>`;
    function render() {
        const filter = get('#hyKind').value;
        const text = get('#hySearch').value.trim().toLowerCase();
        const list = plan.rows.filter(r => (!filter || filter === r.kind) &&
            (!get('#hyTodo').checked || (Object.keys(r.choices).length && !draft.has(r.key))) &&
            [r.title,localized(r.detail),r.day,localized(r.day),cash(r.value)].join(' ').toLowerCase().includes(text));
        get('#hyRows').innerHTML = list.map(r => {
            const choice = draft.get(r.key) || {};
            const canChoose = Object.keys(r.choices).length;
            const category = r.purchase && ['keep','separate'].includes(choice.choice);
            return `<article data-key="${esc(r.key)}"><div><small>${esc(r.kind)} · ${r.day ? date(r.day) : 'Posição atual'}</small>
                <strong>${esc(r.title)}</strong><span>${esc(localized(r.detail))}</span></div>
                <b>${cash(r.value)}</b><div>${canChoose ? `<select aria-label="Decisão para ${esc(r.title)}" data-choice>
                <option value="">Deixar em revisão</option>${options(r.choices,choice.choice)}</select>` : '<span>Somente consulta</span>'}
                ${category ? `<select aria-label="Categoria" data-category><option value="">Escolha a categoria</option>
                ${options(plan.categories,choice.category)}</select>` : ''}</div></article>`;
        }).join('') || '<p>Nenhum item para este filtro.</p>';
        get('#hyCount').textContent = list.length+(list.length===1?' item':' itens')+' · '+draft.size+(draft.size===1?' decisão':' decisões');
    }
    function show() {
        const s = plan.summary;
        const kinds = [...new Set(plan.rows.map(r => r.kind))];
        dialog.innerHTML = header + `<p>${date(plan.start)} a ${date(plan.end)} · ${plan.enabled ? 'Confira antes de aplicar.' : 'Simulação local das decisões. Gravação bloqueada.'}</p>
            <section>${plan.balances.map(a=>`<div><span>${esc(a.name)}</span><strong>${cash(a.balance)}</strong></div>`).join('')}</section>
            <p>Prévia bancária · ${s.imported} novos · ${s.reconciled} conciliados · ${s.updated} atualizados · ${s.transfers} transferências · ${s.unpaired} sem par</p>
            <section id="hyTotals" aria-live="polite"></section>
            <p id="hyScope">Contas conectadas e cartões com data no período. Simule para incluir suas decisões.</p>
            <p>Pagamentos de fatura afetam o caixa. Só retire uma fatura dos gastos quando as compras correspondentes já estiverem registradas. Créditos e investimentos permanecem em consulta.</p>
            ${plan.issues.map(i=>`<p role="alert">${esc(i)}</p>`).join('')}
            <div class="hyFilters"><select id="hyKind" aria-label="Tipo de pendência"><option value="">Todos os tipos</option>
            ${options(Object.fromEntries(kinds.map(k=>[k,k+' ('+plan.rows.filter(r=>r.kind===k).length+')'])))}</select>
            <input id="hySearch" type="search" placeholder="Buscar descrição, banco ou valor" aria-label="Buscar">
            <label><input type="checkbox" id="hyTodo"> Só por decidir</label></div>
            <div id="hyRows"></div><footer><span id="hyCount" aria-live="polite"></span>
            <button class="btn-secondary" data-refresh>Atualizar</button>
            <button class="btn-primary" data-simulate>Simular decisões</button>
            <button class="btn-secondary" data-apply disabled ${plan.enabled ? '' : 'hidden'}>Aplicar sincronização</button></footer>
            <p role="alert" id="hyError"></p>`;
        simulated=false;
        compare(plan.projected);
        render();
    }
    async function open() {
        if (busy) return;
        busy = true;
        draft.clear();
        dialog.innerHTML = header+'<p role="status">Consultando contas e cartões sem alterar lançamentos…</p>';
        if (!dialog.open) dialog.showModal();
        try {
            plan = await call({action:'preview'});
            show();
        } catch (e) {
            dialog.innerHTML = header+'<p role="alert">'+esc(e.message)+'</p><button data-refresh class="btn-secondary">Tentar novamente</button>';
        } finally {busy=false;}
    }
    dialog.addEventListener('input', e => { if (e.target.id === 'hySearch') render(); });
    dialog.addEventListener('change', e => {
        const item = e.target.closest('article');
        if (item) {
            const key = item.dataset.key;
            const row = plan.rows.find(r=>r.key===key);
            const choice = item.querySelector('[data-choice]').value;
            if (choice) draft.set(key,{choice,category:item.querySelector('[data-category]')?.value || row.category});
            else draft.delete(key);
            simulated=false;
            compare(plan.projected);
            get('#hyScope').textContent='Prévia sem decisões. Simule novamente para atualizar os totais.';
            if (row.purchase && ['keep','separate'].includes(choice)) get('#hyTodo').checked=false;
        }
        if (e.target.id !== 'hySearch') render();
    });
    const discard = () => !draft.size || confirm('Descartar as decisões desta prévia?');
    dialog.addEventListener('cancel',e=>{if (busy || !discard()) e.preventDefault();});
    dialog.addEventListener('click',async e=>{
        const button = e.target.closest('button');
        if (!button || busy) return;
        if (button.hasAttribute('data-close') && discard()) dialog.close();
        if (button.hasAttribute('data-refresh') && discard()) return open();
        if (button.hasAttribute('data-simulate')) {
            busy=true;
            button.disabled=true;
            button.textContent='Simulando…';
            get('#hyError').textContent='';
            dialog.querySelectorAll('select,input').forEach(c=>c.disabled=true);
            try {
                const result=await call({action:'simulate',revision:plan.revision,decisions:Object.fromEntries(draft)});
                simulated=true;
                compare(result.projected);
                get('#hyScope').textContent='Totais com as decisões selecionadas · Nenhuma alteração salva.';
                get('#hyTotals').scrollIntoView({block:'nearest'});
            } catch (err) {
                simulated=false;
                compare(plan.projected);
                get('#hyScope').textContent='Prévia sem decisões.';
                get('#hyError').textContent=err.message;
            } finally {
                busy=false;
                button.disabled=false;
                button.textContent='Simular decisões';
                dialog.querySelectorAll('select,input').forEach(c=>c.disabled=false);
            }
            return;
        }
        if (!button.hasAttribute('data-apply') || !plan.enabled || !simulated) return;
        if (!confirm('Sincronizar os lançamentos bancários e saldos da prévia e aplicar '+draft.size+' decisões? Os demais itens em revisão não serão importados.')) return;
        busy=true;
        button.disabled=true;
        dialog.querySelectorAll('select,input').forEach(c=>c.disabled=true);
        try {
            await call({action:'apply',confirm:true,revision:plan.revision,decisions:Object.fromEntries(draft)});
            draft.clear();
            dialog.close();
            showNotification('Sincronização concluída.', 'success');
            await loadAllData();
        } catch (err) {
            if (dialog.open) get('#hyError').textContent=err.message+' Atualize a prévia antes de tentar novamente.';
            else showNotification('Recarregue a página para conferir os dados.', 'error');
        } finally {busy=false;}
    });
    return {open};
})();
