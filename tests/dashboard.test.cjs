const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
process.env.TZ = 'America/Sao_Paulo';

function view() {
    const elements = {};
    const document = {
        addEventListener() {},
        getElementById(id) { return elements[id] ??= {style:{}}; }
    };
    const ctx = vm.createContext({
        document, window: {location: {}}, console,
        localStorage: {getItem: () => null},
        Date: class extends Date {
            constructor(...args) { super(...(args.length ? args : ['2026-12-31T22:00:00-03:00'])); }
        }
    });
    for (const file of ['icons.js', 'dashboard.js', 'goals.js']) {
        vm.runInContext(fs.readFileSync(file, 'utf8'), ctx, {filename:file});
    }
    return {elements, run: code => vm.runInContext(code, ctx)};
}

test('Saldo desconsidera crédito e inclui contas negativas', () => {
    const {run} = view();
    assert.equal(run("cashBalance([{balance:950},{balance:-15},{type:'cartao',balance:3000}])"),935);
});

test('Mês local e metas na virada do ano', () => {
    const {run,elements} = view();
    run("incomes=[{amount:500,month:'2026-12'}]; updateOverviewCharts=()=>{}; updateKPIDeltas=()=>{}; updateOverview()");
    assert.match(elements.monthIncome.textContent,/500/);
    assert.equal(run("calculateDaysRemaining('2027-01-01')"),1);
    assert.equal(run("calculateDaysRemaining('2026-12-31')"),0);
});

test('Fechamento no último dia de fevereiro', () => {
    const {run} = view();
    assert.equal(run('daysToClosing(31,new Date(2026,1,28))'),0);
    assert.equal(run('daysToClosing(31,new Date(2028,1,28))'),1);
    assert.equal(run('daysToClosing(1,new Date(2026,11,31))'),1);
});

test('Texto literal e ícone escolhido nas transações recentes', () => {
    const {run,elements} = view();
    run("categories=[{_id:'1',name:'<Casa>',icon:'car'}]; transactions=[{category_id:'1',month:'2026-12',reason:'<Teste> & Cia',expense:10}]; displayRecentTransactions()");
    const html=elements.recentTransactions.innerHTML;
    assert.ok(html.includes('&lt;Teste&gt; &amp; Cia'));
    assert.ok(html.includes('&lt;Casa&gt;'));
    assert.ok(html.includes(run("fluxIcon('car')")));
    assert.equal(run("categorySymbol({name:'Moradia',icon:'auto'})"),run("fluxIcon('home')"));
});

test('Alertas usam o prazo da API e diferenciam gastos de conquistas', () => {
    const {run,elements}=view();
    run("goals=[{status:'ativa',name:'Curso',target_amount:200,deadline:'2027-01-01',current_amount:50}];checkGoalAlerts()");
    assert.match(elements.goalAlerts.innerHTML,/vence em 1/);
    run("Object.assign(goals[0],{goal_type:'expense_limit',current_amount:240});checkGoalAlerts()");
    assert.match(elements.goalAlerts.innerHTML,/120.0%/);
    assert.doesNotMatch(elements.goalAlerts.innerHTML,/Parabéns/);
    run("goals[0].status='concluida';checkGoalAlerts()");
    assert.equal(elements.goalAlerts.innerHTML,'');
});

test('Metas aparecem uma vez, respeitam os filtros e mantêm o modo manual', () => {
    const {run,elements}=view();
    run("goals=[{_id:'a',name:'Almoço',status:'ativa',goal_type:'expense_limit',target_amount:200,current_amount:40,deadline:'2027-01-01',automatic:true},{_id:'b',name:'Curso',status:'concluida',goal_type:'savings',target_amount:100,current_amount:100,deadline:'2027-01-01'}];filterGoals()");
    assert.equal((elements.goalsContainer.innerHTML.match(/class="goal-card"/g)||[]).length,2);
    elements.goalStatusFilter.value='ativa';
    elements.goalTypeFilter.value='expense_limit';
    run('filterGoals()');
    assert.match(elements.goalsContainer.innerHTML,/Almoço/);
    assert.doesNotMatch(elements.goalsContainer.innerHTML,/Curso|Atualizar/);
    elements.goalStatusFilter.value='concluida';
    elements.goalTypeFilter.value='savings';
    run('filterGoals()');
    assert.match(elements.goalsContainer.innerHTML,/Atualizar/);
    assert.doesNotMatch(elements.goalsContainer.innerHTML,/Almoço/);
});

test('Contagem continua do valor visivel e termina nos centavos corretos', () => {
    const {run, elements} = view();
    run("performance={now:()=>0}; window.matchMedia=()=>({matches:false}); window.requestAnimationFrame=requestAnimationFrame=fn=>{nextFrame=fn;return 1}; cancelAnimationFrame=()=>{}; animateMoney('totalBalance',800); nextFrame(600)");
    assert.equal(elements.totalBalance.textContent, 'R$ 700,00');
    run("animateMoney('totalBalance',-1234.56)");
    assert.equal(elements.totalBalance.textContent, 'R$ 700,00');
    run('nextFrame(1200)');
    assert.equal(elements.totalBalance.textContent, 'R$ -1.234,56');
    run("window.matchMedia=()=>({matches:true}); animateMoney('totalBalance',0.01)");
    assert.equal(elements.totalBalance.textContent, 'R$ 0,01');
});

test('Voltar a uma aba reinicia a contagem, atualizar o mesmo valor preserva o total', () => {
    const {run, elements} = view();
    run("performance={now:()=>0}; window.matchMedia=()=>({matches:false}); window.requestAnimationFrame=requestAnimationFrame=fn=>{nextFrame=fn;return 1}; cancelAnimationFrame=()=>{}; animateMoney('monthIncome',5800); nextFrame(1200); animateMoney('monthIncome',5800)");
    assert.equal(elements.monthIncome.textContent, 'R$ 5.800,00');
    run("animateMoney('monthIncome',5800,true)");
    assert.equal(elements.monthIncome.textContent, 'R$ 0,00');
    run("nextFrame(1200)");
    assert.equal(elements.monthIncome.textContent, 'R$ 5.800,00');
});
