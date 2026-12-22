const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

test('manual mapping survives preview and rejects duplicate destinations', () => {
    const store = new Map([['user', '{"id":"test"}']]);
    let click, change;
    const submit = {dataset:{bank:'draft'}}, alert = {};
    const rows = ['a','b'].map(value => {
        const input = {value,checked:false,closest:()=>row};
        const select = {value:'',options:[{value:''},{value:'manual'}]};
        const row = {input,select,querySelector:s=>s==='input'?input:select};
        return row;
    });
    const dialog = {
        addEventListener:(_,fn)=>change=fn, showModal(){}, close(){},
        querySelector:s=>s==='[role=alert]'?alert:submit,
        querySelectorAll:s=>s==='.bank-option'?rows:rows.map(r=>r.input).filter(i=>s==='input'||i.checked)
    };
    const env = {
        document:{getElementById:id=>id==='bankDialog'?dialog:{addEventListener:(_,fn)=>click=fn}},
        accounts:[{_id:'manual',name:'Principal',type:'corrente'},{name:'Cartão',type:'credito'}],
        localStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)},
        escapeHtml:String,formatCurrency:String,showNotification(){}
    };
    vm.runInNewContext(fs.readFileSync('bank.js','utf8').replace('return {load, badge, check};',
        'return {open(mode){state.mode=mode;preview([{key:"a"},{key:"b"}]);}};')+';this.panel=bankPanel;',env);
    env.panel.open('preview');
    assert.match(dialog.innerHTML,/Vincular a Principal/);
    assert.doesNotMatch(dialog.innerHTML,/Cartão|Conectar e importar/);
    for (const row of rows) {row.input.checked=true;row.select.value='manual';}
    change();
    assert.equal(submit.disabled,true);
    rows[1].input.checked=false;
    change();
    assert.equal(submit.disabled,false);
    click({target:{closest:()=>submit}});
    rows[0].input.checked=false;
    rows[0].select.value='';
    env.panel.open('live');
    assert.equal(rows[0].input.checked,true);
    assert.equal(rows[0].select.value,'manual');
    assert.equal(rows[1].input.checked,false);
});
