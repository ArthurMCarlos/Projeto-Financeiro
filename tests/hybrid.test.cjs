const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('central escapa descrições, simula e mantém a aplicação bloqueada',async () => {
    const events={}, elements={}, requests=[];
    const dialog={
        open:false, showModal(){ this.open=true; },
        addEventListener(name, fn){events[name]=fn;},
        querySelector(id){return elements[id] ||= {value:'',scrollIntoView(){}};},
        querySelectorAll(){return [];}
    };
    const ctx=vm.createContext({
        document:{getElementById:()=>dialog},
        escapeHtml:s=>s.replaceAll('<','&lt;').replaceAll('>','&gt;'),
        formatCurrency:n=>n.toFixed(2),
        apiCall:async (path,opts)=>{
            assert.equal(path,'/api/bank/hybrid');
            const body=JSON.parse(opts.body);
            requests.push(body);
            const projected={income:200,expense:40,net:160};
            if(body.action==='simulate') return {projected:{...projected,net:150}};
            return {revision:'v1',start:'2026-09-24',end:'2026-12-22',issues:[],
                balances:[],enabled:false,summary:{},categories:{c:'Mercado'},current:projected,projected,
                rows:[{key:'x',kind:'Compras',day:'2026-12-15',title:'<img>',value:10,
                    purchase:true,category:'c',choices:{keep:'Importar'}}]};
        }
    });
    vm.runInContext(fs.readFileSync('hybrid.js','utf8'),ctx);
    await vm.runInContext('hybridCenter.open()',ctx);
    assert.match(elements['#hyRows'].innerHTML,/&lt;img&gt;/);
    const item={dataset:{key:'x'},querySelector:s=>s==='[data-choice]'?{value:'keep'}:null};
    events.change({target:{closest:()=>item}});
    const click=name=>events.click({target:{closest:()=>({hasAttribute:a=>a===name})}});
    await click('data-simulate');
    assert.equal(requests[1].decisions.x.category,'c');
    assert.match(elements['#hyTotals'].innerHTML,/150.00/);
    assert.equal(elements['[data-apply]'].disabled,true);
    await click('data-apply');
    assert.deepEqual(requests.map(r=>r.action),['preview','simulate']);
});
