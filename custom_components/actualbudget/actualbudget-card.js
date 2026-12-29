const fields = {
  last_sync:'last_sync', total_balance:'balance', monthly_budget:'budget', monthly_spending:'spending',
  month_end_balance:'forecast', recent_transactions:'transactions', upcoming_payments:'payments'
};

function displayName(state,id) {
  const a=state?.attributes || {};
  const labels={recent_transactions:'Recente transacties',upcoming_payments:'Geplande betalingen',
                month_end_balance:'Eindprognose'};
  return labels[a.actualbudget_kind] || a.actualbudget_name ||
    (a.friendly_name || id || '').replace(/^(?:sensor[.])?(?:actualbudget_)?budget_/i,'');
}

function budgets(hass) {
  const groups = new Map();
  for (const [id,state] of Object.entries(hass.states)) {
    const a = state.attributes;
    const entry = a.actualbudget_id;
    const kind = a.actualbudget_kind;
    if (!entry || !kind || !id.startsWith('sensor.')) continue;
    if (!groups.has(entry)) groups.set(entry,{accounts:[],categories:[]});
    const group = groups.get(entry);
    if (kind === 'account' && !a.closed && !a.off_budget) group.accounts.push(id);
    if (kind === 'category') group.categories.push(id);
    if (Object.hasOwn(fields,kind)) group[fields[kind]] = id;
  }
  return groups;
}

class ActualBudgetEditor extends HTMLElement {
  setConfig(config) { this.config=config; this.render(); }
  set hass(value) { this.data=value; this.render(); }

  change(config) {
    this.config=config;
    this.dispatchEvent(new CustomEvent('config-changed',{
      detail:{config},bubbles:true,composed:true
    }));
    this.render();
  }

  render() {
    if (!this.config || !this.data) return;
    const groups=budgets(this.data);
    const cfg=this.config;
    const manual=Array.isArray(cfg.accounts);
    const entry=cfg.entry || groups.keys().next().value;
    const group=manual ? cfg : groups.get(entry);
    const name=id=>displayName(this.data.states[id],id);
    const signature=JSON.stringify([cfg,Array.from(groups),group?.accounts.map(name),group?.categories.map(name)]);
    if (signature===this.signature) return;
    this.signature=signature;
    this.replaceChildren();
    const label=document.createElement('label');
    label.textContent='Budget ';
    const select=document.createElement('select');
    select.style.cssText='padding:10px;max-width:100%;background:var(--card-background-color);color:inherit;border:1px solid var(--divider-color);border-radius:8px';
    if (manual) select.add(new Option('Handmatige selectie','',true,true));
    for (const [id,g] of groups) {
      const title=[this.data.states[g.balance]?.attributes.friendly_name,name(g.accounts[0])].filter(Boolean).join(' · ');
      select.add(new Option(title || id,id,false,!manual && id===entry));
    }
    if (!manual && !groups.has(entry)) select.add(new Option('Budget niet beschikbaar','',true,true));
    select.onchange=()=>{ if (select.value) this.change({type:cfg.type,entry:select.value}); };
    label.append(select);
    this.append(label);
    if (!group) return;
    const hidden=new Set(cfg.hidden || []);
    const section=(title,ids)=>{
      if (!ids.length) return;
      const heading=document.createElement('h4');
      heading.textContent=title;
      this.append(heading);
      for (const id of ids) {
        const row=document.createElement('label');
        row.style.cssText='display:block;padding:6px;cursor:pointer';
        const input=document.createElement('input');
        input.type='checkbox';
        input.checked=!hidden.has(id);
        input.onchange=()=>{
          if (input.checked) hidden.delete(id); else hidden.add(id);
          this.change({...cfg,hidden:[...hidden]});
        };
        row.append(input,' '+(cfg.names?.[id] || name(id)));
        this.append(row);
      }
    };
    section('Rekeningen',group.accounts);
    for (const [key,label] of [['hide_transfers','Verberg interne overboekingen'],
                               ['hide_empty','Verberg categorieën zonder budget en uitgaven'],
                               ['collapsed','Start met ingeklapte categorieën']]) {
      const row=document.createElement('label');
      row.style.cssText='display:block;padding:8px 0';
      const box=document.createElement('input');
      box.type='checkbox';
      box.checked=Boolean(cfg[key]);
      box.onchange=()=>this.change({...cfg,[key]:box.checked});
      row.append(box,' '+label);
      this.append(row);
    }
    section('Categorieën',group.categories);
    section('Prognose en details',[group.forecast,group.transactions,group.payments].filter(Boolean));
  }
}

class ActualOverzicht extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:'open'});
  }

  connectedCallback() {
    this.updateSync();
    this.clock=setInterval(()=>this.updateSync(),30000);
  }

  disconnectedCallback() { clearInterval(this.clock); }

  updateSync() {
    const root=this.shadowRoot;
    const button=root.querySelector('.sync');
    if (!button) return;
    const sensor=this.data.states[this.config.last_sync];
    const busy=Boolean(this.pending || sensor?.attributes.syncing);
    button.disabled=busy || !this.syncEntry;
    button.setAttribute('aria-busy',String(busy));
    button.querySelector('span').textContent=busy?'Bezig…':'Sync nu';
    const status=root.querySelector('.status');
    status.textContent=this.syncFailure?.entry===this.syncEntry ? this.syncFailure.message : '';
    const time=root.querySelector('time');
    const stamp=sensor?.attributes.last_bank_sync;
    const date=new Date(stamp);
    if (!this.syncEntry || !stamp || !Number.isFinite(date.getTime())) {
      time.textContent=!this.syncEntry ? 'Kies één budget' : 'Nog geen banksync bekend';
      time.removeAttribute('datetime');
      return;
    }
    const zone=this.data.locale?.time_zone==='local' ? undefined : this.data.config?.time_zone;
    const format=(options)=>date.toLocaleString('nl-NL',{timeZone:zone,...options});
    const minutes=Math.max(0,Math.floor((Date.now()-date.getTime())/60000));
    const ago=minutes<1?'zojuist':minutes<60?minutes+' min geleden':
      minutes<1440?Math.floor(minutes/60)+' uur geleden':
      new Intl.RelativeTimeFormat('nl-NL').format(-Math.floor(minutes/1440),'day');
    time.dateTime=stamp;
    time.title=format({dateStyle:'long',timeStyle:'short'});
    time.textContent=ago+' · '+format(minutes<1440?{timeStyle:'short'}:
      {day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
  }

  async syncBank() {
    const entry=this.syncEntry;
    if (!entry || this.pending || this.data.states[this.config.last_sync]?.attributes.syncing) return;
    this.pending=true;
    this.syncFailure=null;
    this.updateSync();
    try {
      await this.data.callService('actualbudget','bank_sync',{config_entry_id:entry});
    } catch (error) {
      this.syncFailure={entry,message:error?.message || 'Banksync mislukt. Probeer het opnieuw.'};
    } finally {
      this.pending=false;
      this.updateSync();
    }
  }

  static getConfigElement() { return document.createElement('actualbudget-card-editor'); }
  static getStubConfig(hass) {
    const entry=hass && budgets(hass).keys().next().value;
    return entry ? {entry} : {};
  }

  setConfig(config) {
    if (this.source?.collapsed !== config.collapsed || this.source?.entry !== config.entry)
      this.categoriesOpen=!config.collapsed;
    this.source=config;
    this.previous=null;
    this.selected=config.entry;
    if (this.data) this.hass=this.data;
  }

  set hass(hass) {
    this.data=hass;
    if (!this.source) return;
    const cfg=this.source;
    let group=cfg;
    if (!cfg.accounts && !cfg.categories) {
      const groups=budgets(hass);
      this.selected ??= groups.keys().next().value;
      group=groups.get(this.selected);
      if (!group) {
        this.previous=null;
        this.shadowRoot.innerHTML='<ha-card style="padding:20px">Geen Actual Budget-sensoren beschikbaar.</ha-card>';
        return;
      }
    }
    const config={...group,...cfg};
    const hidden=new Set(cfg.hidden || []);
    for (const key of ['accounts','categories']) {
      const ids=config[key] || [];
      if (!Array.isArray(ids) || ids.some(id=>!/^sensor\.\w+$/.test(id)))
        throw new Error('Controleer de sensoren voor '+key);
      config[key]=[...new Set(ids)].filter(id=>!hidden.has(id));
    }
    for (const key of ['forecast','payments','transactions'])
      if (hidden.has(config[key])) delete config[key];
    this.config=config;
    this.ids=[...config.accounts,...config.categories];
    this.detailCount=this.ids.length;
    this.ids.push(...Object.values(fields).map(key=>config[key]).filter(Boolean));
    const entries=new Set(this.ids.map(id=>hass.states[id]?.attributes.actualbudget_id).filter(Boolean));
    if (cfg.entry) entries.add(cfg.entry);
    this.syncEntry=entries.size===1 ? [...entries][0] : null;
    if (this.syncEntry && !config.last_sync) {
      config.last_sync=budgets(hass).get(this.syncEntry)?.last_sync;
      if (config.last_sync) this.ids.push(config.last_sync);
    }
    const states = this.ids.map(id => hass.states[id]);
    if (this.previous?.length===states.length && states.every((s,i)=>s===this.previous[i])) return;
    this.previous = states;
    const metric = key=>hass.states[this.config[key]];
    const financial = states.slice(0,this.detailCount);
    const split = this.config.accounts.length;
    const units = new Set(states.map(s=>s?.attributes.unit_of_measurement).filter(Boolean));
    const root = this.shadowRoot;
    if (units.size>1) {
      root.innerHTML='<ha-card style="padding:20px">Kies sensoren met dezelfde valuta.</ha-card>';
      return;
    }
    const rawUnit = [...units][0] || 'EUR';
    const unit = ({'€':'EUR','$':'USD','£':'GBP'})[rawUnit] || rawUnit;
    const formatter = new Intl.NumberFormat('nl-NL', /^[a-z]{3}$/i.test(unit)
      ? {style:'currency',currency:unit} : {minimumFractionDigits:2});
    const money = n => Number.isFinite(n) ? formatter.format(n || 0) + (formatter.resolvedOptions().currency ? "" : " "+unit) : '—';
    const rows = financial.map((s,i)=>{
      const a = s?.attributes || {};
      const valid = Number.isFinite(Number(s?.state));
      return {
        name:this.config.names?.[this.ids[i]] || displayName(s,this.ids[i]),
        value:valid ? Number(s.state) : NaN,
        budget:valid ? Number(a.current_budgeted ?? a.current_amount) : NaN,
        spent:valid ? -Number(a.current_spent) : NaN
      };
    });
    const sum = (list,key)=>list.reduce((v,r)=>v+r[key],0);
    const categories = rows.slice(split);
    const total = this.config.balance ? Number(metric('balance')?.state) : sum(rows.slice(0,split),'value');
    const budget = this.config.budget ? Number(metric('budget')?.state) : sum(categories,'budget');
    const spent = this.config.spending ? Number(metric('spending')?.state) : sum(categories,'spent');
    const left = budget-spent;
    const percent = budget>0 && isFinite(spent) ? Math.round(100*spent/budget) : null;
    const bar = (n,b)=> Math.min(100,Math.max(0,b>0 ? 100*n/b : n>0 ? 100 : 0)) || 0;
    root.innerHTML = `
      <style>
        :host{display:block}
        ha-card{display:block;padding:18px;color:var(--primary-text-color);font-variant-numeric:tabular-nums;
          --accent:var(--primary-color,#16867b);--soft:color-mix(in srgb,var(--accent) 10%,transparent);
          --line:var(--divider-color,#8883);--bad:var(--error-color,#df5252)}
        header,button,.flex{display:flex;align-items:center;gap:12px}
        header{font-size:17px;font-weight:600;margin-bottom:16px}
        header ha-icon{color:var(--accent)}
        section{padding:18px;border-radius:18px;background:linear-gradient(115deg,var(--soft),color-mix(in srgb,var(--accent) 4%,transparent))}
        small{display:block;color:var(--secondary-text-color);font-size:12px;line-height:1.6}
        strong{display:block;font-size:clamp(23px,6vw,32px);letter-spacing:-.7px;margin:3px 0 16px}
        .flex{border-top:1px solid var(--line);padding-top:14px;flex-wrap:wrap}
        .ring{width:64px;height:64px;display:grid;place-items:center;position:relative;font-weight:600}
        svg{position:absolute;inset:0;transform:rotate(-90deg)}
        .grow{flex:1;min-width:0;overflow-wrap:anywhere}
        h3{margin:20px 0 5px;font-size:14px}
        button{background:none;border:0;border-radius:10px;padding:10px 4px;font:inherit;color:inherit;width:100%;cursor:pointer;text-align:left;flex-wrap:wrap}
        header{flex-wrap:wrap}
        header .grow{min-width:135px}
        header small{font-weight:400;margin-top:3px}
        button.sync{width:auto;gap:6px;min-height:44px;padding:8px 12px;border-radius:22px;
          color:var(--accent);background:var(--soft);font-size:14px;--mdc-icon-size:18px}
        .sync:disabled{opacity:.65;cursor:default}
        .sync:not(:disabled):hover{box-shadow:inset 0 0 0 1px var(--accent)}
        .status:not(:empty){margin-bottom:12px;overflow-wrap:anywhere}
        @media(prefers-reduced-motion:no-preference){
          .sync[aria-busy=true] ha-icon{animation:rotate 1.2s linear infinite}
          @keyframes rotate{to{transform:rotate(360deg)}}
        }
        button:hover,i{background:var(--soft)}
        i{border-radius:12px;padding:8px;color:var(--accent);--mdc-icon-size:20px}
        b{font-weight:550}
        .bad{color:var(--bad)}
        .track{height:5px;border-radius:6px;background:var(--line);margin-top:7px;overflow:hidden}
        .track div{height:100%;border-radius:6px;background:var(--accent)}
        .track .bad{background:var(--bad)}
      </style>
      <ha-card>
        <header>
          <div class="grow">Actual Budget<small>Laatste banksync<br><time></time></small></div>
          <button type="button" class="sync" aria-label="Sync nuhroniseren en budget verversen">
            <ha-icon icon="mdi:sync"></ha-icon><span>Sync nu</span>
          </button>
        </header>
        <small class="status bad" role="alert"></small>
        <section>
          <small>Totaalsaldo</small><strong class="${total<0?'bad':''}">${money(total)}</strong>
          ${this.config.forecast ? `<small style="margin:-12px 0 16px">Eindprognose · ${money(Number(metric('forecast')?.state))}</small>` : ''}
          <div class="flex">
            <div class="ring ${left<0?'bad':''}">
              <svg viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke-width="5">
                <circle cx="32" cy="32" r="28" stroke="var(--line)"/>
                <circle cx="32" cy="32" r="28" stroke="${left<0?'var(--bad)':'var(--accent)'}"
                 pathLength="100" stroke-dasharray="${bar(spent,budget)} 100" stroke-linecap="round"/>
              </svg>${percent===null?'—':percent+'%'}
            </div>
            <div class="grow"><small>Deze maand uitgegeven</small>
              <b>${money(spent)}</b> van ${money(budget)}
              <small class="${left<0?'bad':''}">${money(Math.abs(left))} ${left<0?'boven budget':'over'}</small>
            </div>
          </div>
        </section>
        ${rows.map((r,i)=>{
          const category = i>=split;
          const missing = !isFinite(category?r.spent+r.budget:r.value);
          return `${i===0 && split?'<h3>Rekeningen</h3>':i===split?'<h3>Uitgaven per categorie</h3>':''}
            <button class="row" type="button">
              <i><ha-icon icon="${category?'mdi:tag-outline':'mdi:bank-outline'}"></ha-icon></i>
              <div class="grow"><span></span>
                ${category&&!missing?`<div class="track"><div class="${r.spent>r.budget?'bad':''}" style="width:${bar(r.spent,r.budget)}%"></div></div>`:''}
              </div>
              <div style="text-align:right">${missing?'<small>Niet beschikbaar</small>':
                category?`<b class="${r.spent>r.budget?'bad':''}">${money(r.spent)}</b><small>van ${money(r.budget)}</small>`:
                `<b class="${r.value<0?'bad':''}">${money(r.value)}</b>`}</div>
            </button>`;
        }).join('')}
      </ha-card>`;
    root.querySelector('.sync').onclick=()=>this.syncBank();
    this.updateSync();
    const categoryRows=[...root.querySelectorAll('.row')].slice(split);
    if (categoryRows.length) {
      const heading=categoryRows[0].previousElementSibling;
      const details=document.createElement('details');
      const summary=document.createElement('summary');
      summary.style.cssText='cursor:pointer;font-weight:600;margin:20px 0 5px';
      details.open=this.categoriesOpen ?? true;
      details.ontoggle=()=>{
        if (details.isConnected) this.categoriesOpen=details.open;
      };
      details.append(summary);
      heading.replaceWith(details);
      let count=0;
      categoryRows.forEach((button,index)=>{
        const row=rows[split+index];
        details.append(button);
        if (cfg.hide_empty && row.budget===0 && row.spent===0)
          button.style.display='none';
        else count++;
      });
      summary.textContent='Uitgaven per categorie ('+count+')';
      details.hidden=count===0;
    }
    const section = root.querySelector('section');
    const activity = metric('spending')?.attributes;
    if (activity?.daily) {
      const entries = Object.entries(activity.daily);
      const peak = Math.max(1,...entries.map(([,v])=>Math.abs(v)));
      const chart = document.createElement('div');
      chart.style.cssText='display:flex;align-items:end;gap:3px;height:46px;margin:14px 0 5px';
      for (const [date,value] of entries) {
        const bar = document.createElement('div');
        bar.title = date+' · '+money(value);
        bar.style.cssText='flex:1;border-radius:4px;height:'+Math.max(4,100*Math.abs(value)/peak)+
          '%;background:'+(value<0?'var(--bad)':value?'var(--accent)':'var(--line)');
        chart.append(bar);
      }
      const note = document.createElement('small');
      note.textContent='Per dag · Vorige maand '+money(activity.previous_month);
      section.append(chart,note);
    }
    const feed=metric('transactions')?.attributes;
    const recent=cfg.hide_transfers
      ? feed?.without_transfers ?? feed?.recent_transactions?.filter(t=>!t.transfer)
      : feed?.recent_transactions;
    for (const [key, history, title] of [
      ['transactions', recent, 'Recente transacties'],
      ['payments', metric('payments')?.attributes.payments, 'Geplande betalingen · 31 dagen']
    ]) {
      if (!this.config[key]) continue;
      const card = root.querySelector('ha-card');
      const heading = document.createElement('h3');
      heading.textContent = title;
      card.append(heading);
      if (!Array.isArray(history) || !history.length) {
        const note = document.createElement('small');
        note.textContent = Array.isArray(history) ? 'Geen boekingen' : 'Transactiegegevens niet beschikbaar';
        card.append(note);
      } else for (const t of history.slice(0,key==="transactions"?5:history.length)) {
        const item = document.createElement('div');
        item.className = 'flex';
        item.style.padding = '10px 0';
        item.innerHTML = '<div class="grow"><span></span><small></small></div><b></b>';
        item.querySelector('span').textContent = t.label;
        const details=t.transfer ? ['Interne overboeking'] : [t.account,t.category];
        item.querySelector('small').textContent =
          [t.date.split('-').reverse().join('-'),...details].filter(Boolean).join(' · ');
        if (t.possible_duplicate) {
          const warning=document.createElement('small');
          warning.textContent='⚠ Mogelijk dubbel';
          warning.style.fontWeight='600';
          warning.style.color='var(--primary-text-color)';
          item.querySelector('.grow').append(warning);
        }
        const amount = item.querySelector('b');
        amount.textContent = t.transfer ? money(Math.abs(t.amount)) : (t.amount>0?'+':'')+money(t.amount);
        if (!t.transfer && t.amount>0) amount.style.color='var(--success-color,#21966d)';
        card.append(item);
      }
    }
    root.querySelectorAll('.row').forEach((button,i)=>{
      button.querySelector('span').textContent=rows[i].name;
      button.onclick=()=>this.dispatchEvent(new CustomEvent('hass-more-info',{
        bubbles:true,composed:true,detail:{entityId:this.ids[i]}
      }));
    });
  }

  getCardSize() { return Math.ceil(this.offsetHeight/50) || 10; }
}
if (!customElements.get('actualbudget-card-editor'))
  customElements.define('actualbudget-card-editor',ActualBudgetEditor);
if (!customElements.get('actualbudget-card'))
  customElements.define('actualbudget-card',ActualOverzicht);
window.customCards ??= [];
if (!window.customCards.some(card=>card.type==='actualbudget-card'))
  window.customCards.push({type:'actualbudget-card',name:'Actual Budget',preview:true,
    description:'Rekeningen, maandbudget, uitgaven en geplande betalingen.'});
