const cardCenter = (() => {
    const dialog = document.getElementById('cardCenter');
    const esc = escapeHtml;
    const money = n => 'R$ ' + formatCurrency(n);
    const date = d => d.split('-').reverse().join('/');
    const labels = {keep:'Manter compra', duplicate:'Duplicada', ignore:'Ignorar', payment:'Pagamento de fatura',
        refund:'Estorno', other:'Outro crédito'};
    const tabs = {all:'Todos', matches:'Duplicidades', plans:'Parcelas', credits:'Créditos', done:'Revisados'};
    const api = fields => apiCall('/api/bank/cards', {method:'POST', body:JSON.stringify(fields)});
    let data, cards, tab, selected, saving = false;
    const get = id => dialog.querySelector('#cc' + id);
    const options = (entries, value) => entries.map(([id,name]) =>
        `<option value="${esc(id)}" ${value===id?'selected':''}>${esc(name)}</option>`).join('');
    const plan = r => !r.credit && r.total > 1;
    const title = r => esc(r.title) + (plan(r) ? ` · ${r.number || '?'}/${r.total}` : '');
    const matches = (r,key) => ({all:true, matches:!!r.matches.length, plans:plan(r), credits:r.credit, done:!!r.decision})[key];

    function shell(content) {
        dialog.innerHTML = `<header><div><small>MEU PLUGGY &nbsp; / &nbsp; PRÉVIA</small>
            <h2 id="ccTitle">Central de conciliação de cartões</h2></div>
            <button class="btn-icon" data-close aria-label="Fechar">×</button></header>${content}`;
    }

    async function open() {
        if (saving) return;
        shell('<p role="status">Consultando os últimos 90 dias…</p>');
        if (!dialog.open) dialog.showModal();
        const loading = dialog.querySelector('[role=status]');
        try {
            const result = await api({action:'review'});
            if (!dialog.open || !loading.isConnected) return;
            data = result;
            cards = new Map(data.cards.map(c => [c.key,c]));
            tab = 'all';
            selected = null;
            shell(`<div class="cc-intro"><p>${date(data.start)} a ${date(data.end)} · Só as decisões são salvas. Nenhum lançamento será importado.</p>
                <button data-refresh class="btn-secondary">Atualizar</button></div>
                ${data.errors.map(e=>`<p role="alert">${esc(e)}</p>`).join('')}
                <div class="cc-filters"><select id="ccBank" aria-label="Cartão"><option value="">Todos os cartões</option>
                ${options(data.cards.map(c=>[c.key, c.bank+' · '+data.rows.filter(r=>r.card===c.key).length+(c.local?'':' · Sem vínculo')]))}</select>
                <input type="search" id="ccSearch" aria-label="Buscar compra" placeholder="Descrição ou valor">
                <label><input type="checkbox" id="ccPending"> Só não revisados</label></div>
                <div id="ccTabs"></div><div class="cc-grid"><div id="ccList"></div>
                <section id="ccDetail" aria-label="Revisar lançamento"></section></div>
                <footer><span id="ccProgress"></span><span id="ccNotice" role="status"></span></footer>`);
            get('Search').oninput = () => render(true);
            get('Bank').onchange = get('Pending').onchange = () => render(true);
            render(true);
        } catch (e) {
            if (loading.isConnected) shell(`<p role="alert">${esc(e.message)}</p><button data-refresh class="btn-secondary">Tentar novamente</button>`);
        }
    }

    function render(reset=false) {
        const query = get('Search').value.trim().toLowerCase();
        const base = data.rows.filter(r => (!get('Bank').value || r.card===get('Bank').value)
            && (!query || (r.title+' '+money(r.amount)).toLowerCase().includes(query)));
        const filtered = key => base.filter(r => matches(r,key) && (key==='done' || !get('Pending').checked || !r.decision));
        get('Tabs').innerHTML = Object.entries(tabs).map(([key,name]) =>
            `<button data-tab="${key}" aria-pressed="${tab===key}">${name} <b>${filtered(key).length}</b></button>`).join('');
        const rows = filtered(tab);
        if (reset || !rows.includes(selected)) selected = rows[0];
        get('List').innerHTML = rows.map(r => `<button class="cc-row" data-index="${data.rows.indexOf(r)}" aria-pressed="${r===selected}">
            <span><strong>${title(r)}</strong><small>${esc(cards.get(r.card).bank)} · ${date(r.day)}${r.pending?' · Pendente':''}</small></span>
            <span><strong>${r.credit?'+ ':''}${money(r.amount)}</strong>
            <small class="${r.decision?'cc-ok':r.matches.length?'cc-warn':''}">${labels[r.decision] || (r.matches.length?'Comparar':r.payment?'Possível fatura':r.credit?'Crédito':'Revisar')}</small></span>
            </button>`).join('') || '<p>Nenhum lançamento para este filtro.</p>';
        if (reset) get('List').scrollTop = 0;
        get('Progress').textContent = `${data.rows.filter(r=>r.decision).length} de ${data.rows.length} revisados`;
        detail();
    }

    function schedule(r) {
        if (!plan(r)) return '';
        if (!r.number || r.number > r.total || r.total > 240) return '<p>Dados insuficientes para estimar as próximas parcelas.</p>';
        if (r.number === r.total) return '<p>Última parcela informada.</p>';
        const month = d => Number(d.slice(0,4))*12 + Number(d.slice(5,7))-1;
        const first = month(r.day)-r.number+1;
        const future = [];
        for (let n=r.number+1; n<=r.total; n++) {
            const m = first+n-1;
            if (m <= month(data.end)) continue;
            future.push(`<li>${String(m%12+1).padStart(2,'0')}/${Math.floor(m/12)} · ${n}/${r.total}<b>${money(r.amount)}</b></li>`);
        }
        return future.length ? `<details open><summary>Parcelas futuras estimadas</summary>
            <small>Projeção mensal desta compra pelo valor atual. Datas e valores podem mudar na fatura.</small><ul>${future.join('')}</ul></details>`
            : '<small>Sem parcelas futuras pela projeção mensal.</small>';
    }

    function detail() {
        const r = selected;
        if (!r) { get('Detail').innerHTML = '<p>Selecione outro filtro para continuar.</p>'; return; }
        const card = cards.get(r.card);
        const actions = r.credit ? ['payment','refund','other'] : ['keep','duplicate','ignore'];
        const compare = r.matches.map((m,i) => `<label class="cc-match"><input type="radio" name="ccMatch" value="${i}"
            ${(r.match===m.id || (!r.match && r.matches.length===1))?'checked':''}>
            <span><strong>${esc(m.title)} · ${money(r.amount)}</strong>
            <small>${date(m.day)} · ${esc(m.account)} · ${m.manual?'Manual':'Banco'}</small>
            <small>${esc(data.categories[m.category] || 'Sem categoria')} · ${m.exact?'Mesmo cartão, dia e descrição':m.same?'Mesmo cartão':'Outra conta ou sem vínculo'}</small></span></label>`).join('');
        get('Detail').innerHTML = `<div class="cc-body"><small>${esc(card.local || card.bank+' · Sem vínculo')} · ${date(r.day)} · ${r.pending?'Pendente':'Efetivado'}</small>
            <h3>${title(r)}</h3><strong class="cc-value">${r.credit?'+ ':''}${money(r.amount)}</strong>
            ${schedule(r)}
            ${r.credit?`<p>${r.payment?'Possível pagamento de fatura. ':''}Confira a origem. Um pagamento de fatura não é uma nova receita.</p>
              ${r.bills?.length ? '<h4>Possíveis pagamentos no Fluxy</h4>' + r.bills.map(b=>
                `<small>${date(b.day)} · ${esc(b.title)} · ${esc(b.account)} · ${money(r.amount)}</small>`).join('') : ''}`:
              compare?`<h4>Comparar com o Fluxy</h4><small>Mesmo valor e datas próximas. Marque “Duplicada” se for a mesma compra ou “Manter compra” se forem diferentes.</small>${compare}`:
              '<p>Nenhuma correspondência encontrada pelo valor e pela data.</p>'}
            ${!r.credit?`<label>Categoria para manter a compra<select id="ccCategory"><option value="">Escolha uma categoria</option>
              ${options(Object.entries(data.categories).sort((a,b)=>a[1].localeCompare(b[1])), r.category)}</select></label>`:''}
            </div><div class="cc-actions">${actions.filter(a=>a!=='duplicate'||compare).map(a=>
              `<button data-decision="${a}" class="${r.decision===a || (!r.decision && a==='keep' && !compare)?'btn-primary':'btn-secondary'}">${labels[a]}</button>`).join('')}
            ${r.decision?'<button class="btn-secondary" data-decision="">Desfazer revisão</button>':''}
            <small>${r.decision?'Salvo · '+labels[r.decision]:'Escolha uma ação para salvar a revisão.'}</small></div>`;
    }

    async function save(decision) {
        const r = selected;
        const match = r.matches[get('Detail').querySelector('input:checked')?.value]?.id || '';
        const category = get('Category')?.value || '';
        const note = get('Notice');
        if (decision==='duplicate' && !match) { note.textContent='Escolha o lançamento correspondente.'; return; }
        if (decision==='keep' && !category) { note.textContent='Escolha a categoria.'; return; }
        if (decision==='duplicate' && data.rows.some(o=>o!==r && o.decision==='duplicate' && o.match===match)) {
            note.textContent='Esta despesa já foi usada em outra revisão.'; return;
        }
        saving = true;
        dialog.querySelectorAll('button:not([data-close]),select,input').forEach(el=>el.disabled=true);
        note.textContent='Salvando…';
        try {
            const result = await api({action:'save',token:r.token,version:r.version,decision,match,category});
            Object.assign(r,{decision,version:result.version,match:decision==='duplicate'?match:'',
                category:decision==='keep'?category:r.suggested});
            render();
            note.textContent = decision ? 'Revisão salva' : 'Revisão desfeita';
        } catch (e) { note.textContent=e.message; }
        finally {
            saving=false;
            dialog.querySelectorAll('button,select,input').forEach(el=>el.disabled=false);
        }
    }

    dialog.addEventListener('click', e=>{
        const btn=e.target.closest('button');
        if (!btn) return;
        const d=btn.dataset;
        if ('close' in d) return dialog.close();
        if (saving) return;
        if ('refresh' in d) return open();
        get('Notice').textContent='';
        if (d.tab) {
            tab=d.tab;
            if (tab==='done') get('Pending').checked=false;
            render(true);
        }
        if ('index' in d) {
            selected=data.rows[Number(d.index)];
            render();
            if (window.innerWidth<=760) get('Detail').scrollIntoView({block:'start'});
        }
        if ('decision' in d) save(d.decision);
    });
    return {open};
})();
