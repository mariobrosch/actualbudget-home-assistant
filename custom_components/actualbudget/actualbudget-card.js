class ActualOverzicht extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:'open'});
  }

  setConfig(config) {
    for (const key of ['accounts','categories']) {
      if (!Array.isArray(config[key]) || !config[key].length ||
          config[key].some(id => !/^sensor\.\w+$/.test(id)) ||
          new Set(config[key]).size !== config[key].length)
        throw new Error('Vul '+key+' met unieke sensor-ID’s.');
    }
    this.config = config;
    this.ids = [...config.accounts,...config.categories];
    this.detailCount = this.ids.length;
    this.ids.push(...['balance','budget','spending','forecast','transactions','payments']
      .map(key=>config[key]).filter(Boolean));
    this.previous = null;
    if (this.data) this.hass = this.data;
  }

  set hass(hass) {
    this.data = hass;
    if (!this.ids) return;
    const states = this.ids.map(id => hass.states[id]);
    if (this.previous && states.every((s,i)=>s===this.previous[i])) return;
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
        name:this.config.names?.[this.ids[i]] || a.friendly_name || this.ids[i],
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
        button:hover,i{background:var(--soft)}
        i{border-radius:12px;padding:8px;color:var(--accent);--mdc-icon-size:20px}
        b{font-weight:550}
        .bad{color:var(--bad)}
        .track{height:5px;border-radius:6px;background:var(--line);margin-top:7px;overflow:hidden}
        .track div{height:100%;border-radius:6px;background:var(--accent)}
        .track .bad{background:var(--bad)}
      </style>
      <ha-card>
        <header><ha-icon icon="mdi:wallet-outline"></ha-icon>Actual Budget</header>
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
          return `${i===0?'<h3>Rekeningen</h3>':i===split?'<h3>Uitgaven per categorie</h3>':''}
            <button type="button">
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
    for (const [key, history, title] of [
      ['transactions', metric('transactions')?.attributes.recent_transactions, 'Laatste 5 transacties'],
      ['payments', metric('payments')?.attributes.payments, 'Gepland · komende 31 dagen']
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
        item.querySelector('small').textContent = t.date.split('-').reverse().join('-')+' · '+[t.account,t.category].filter(Boolean).join(' · ');
        const amount = item.querySelector('b');
        amount.textContent = (t.amount>0?'+':'')+money(t.amount);
        if (t.amount>0) amount.style.color='var(--success-color,#21966d)';
        card.append(item);
      }
    }
    root.querySelectorAll('button').forEach((button,i)=>{
      button.querySelector('span').textContent=rows[i].name;
      button.onclick=()=>this.dispatchEvent(new CustomEvent('hass-more-info',{
        bubbles:true,composed:true,detail:{entityId:this.ids[i]}
      }));
    });
  }

  getCardSize() { return Math.ceil(this.offsetHeight/50) || 10; }
}
customElements.define('actualbudget-card',ActualOverzicht);
