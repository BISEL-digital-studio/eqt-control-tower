const $ = selector => document.querySelector(selector);
const num = n => n.toLocaleString("en-US");
const usd = n => n.toLocaleString("en-US", {style:"currency", currency:"USD"});
const esc = s => String(s).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const sum = (rows,key) => rows.reduce((n,r) => n + r[key],0);
const badge = d => `<span class="${d.flagged?"bad":"good"}">${d.flagged?"Misconfigured":"Correct"}</span>`;
const metric = (label,value,note) => `<article><strong>${label}</strong><b>${value}</b><p>${note}</p></article>`;
let data, page = 1, sort = "orders", direction = -1;
const columns = {deal_title:"Deal", merchant_name:"Merchant", category:"Category", flagged:"Configuration",
  orders:"Orders", pending:"Open", refunds:"Refunds", exposure:"Hist. exposure"};

function overview() {
  const {deals,unit,standard,run,matches,contact_cost} = data;
  const bad = deals.filter(d => d.flagged);
  const orders = sum(bad,"orders"), pending = sum(bad,"pending");
  const merchants = new Set(bad.map(d=>d.merchant_id)).size;
  $("#intro").textContent = bad.length
    ? `EQT found ${num(bad.length)} deals wrongly marked Final Sale, affecting ${num(orders)} orders across ${num(merchants)} merchants.`
    : `EQT found no wrongly marked Final Sale deals among ${num(deals.length)}.`;
  $("#summary").innerHTML =
    metric("Misconfigured",num(bad.length),`${(100*bad.length/deals.length).toFixed(1)}% of Final Sale · ${num(deals.length-bad.length)} correct`) +
    metric("Affected orders",num(orders),`${num(new Set(bad.map(d=>d.merchant_id)).size)} merchants with flagged deals`) +
    metric("Historical exposure",usd(orders*unit),"Estimated across affected orders") +
    metric("Open-order exposure",usd(pending*unit),`${num(pending)} open · included in historical`);
  $("#compare").innerHTML = "<h2>Final Sale comparison</h2>" + [bad,deals.filter(d=>!d.flagged)].map(group=>{
    const orders = sum(group,"orders");
    return `<div>${badge(group[0])}<strong>${num(group.length)} deals</strong>
      <strong>${num(orders)} orders</strong><strong>${orders?usd(sum(group,"refunds")/orders):"—"} refunded / order</strong></div>`;
  }).join("");
  $("#evidence div").innerHTML = `
    <p>${standard.name}. Owner: ${standard.owner}. Allowed breaches: ${standard.limit}.</p>
    <code>${esc(standard.measure)}</code>
    <p>Source: deals.csv, merchants.csv, orders.csv and cs_contacts.csv. ${matches?"Counts and exposure agree with":"Check snapshot differences against"} run ${run}.</p>
    <p>Exposure uses the platform difference in refunds per order plus the difference in contacts per order at ${usd(contact_cost)} per contact.
    The baseline includes all unflagged policies. We apply the unrounded rate (about ${usd(unit)}) to affected orders.
    Open orders are unredeemed with no refund requested. The estimates overlap and establish neither causation nor savings.</p>
    <p>Summary figures cover the full snapshot. Filters below update the distributions and deal list.</p>`;
  for (const c of [...new Set(deals.map(d=>d.category))].sort()) $("#category").add(new Option(c,c));
  deals.forEach(d => d.exposure = d.flagged ? d.orders*unit : null);
}

function distribution(rows,key,title) {
  const groups = new Map();
  for (const d of rows) {
    const id = d[key];
    if (!groups.has(id)) groups.set(id,{id,label:key==="category"?id:d.merchant_name,n:0});
    groups.get(id).n++;
  }
  const sorted = [...groups.values()].sort((a,b)=>b.n-a.n || a.label.localeCompare(b.label));
  return `<article><header><h2>${title}</h2><p>${num(sorted.length)} total · by deals</p></header>
    <div class="bars">${sorted.map(g=>`<button data-key="${key}" data-id="${esc(g.id)}" title="${esc(g.id)}">
    ${esc(g.label)}<i style="--width:${100*g.n/sorted[0].n}%"></i><strong>${num(g.n)}</strong></button>`).join("") || "No matches"}</div></article>`;
}

function render() {
  const query = id => $(id).value.toLowerCase().trim();
  const status = query("#status");
  const rows = data.deals.filter(d =>
    [d.deal_title,d.deal_id].some(v=>v.toLowerCase().includes(query("#deal"))) &&
    [d.merchant_name,d.merchant_id].some(v=>v.toLowerCase().includes(query("#merchant"))) &&
    (!$("#category").value || d.category === $("#category").value) &&
    (status==="all" || d.flagged === (status==="bad")));
  $("#distribution").innerHTML = distribution(rows,"category","Category breakdown") +
    distribution(rows,"merchant_id",status==="bad" ? "Most affected merchants" : "Merchants");
  const size = Number($("#size").value), start = (page-1)*size, pages = Math.ceil(rows.length/size);
  rows.sort((a,b)=>{
    const x=a[sort], y=b[sort];
    const cmp = typeof x==="string" ? x.localeCompare(y) : (x??-1)-(y??-1);
    return direction*cmp || a.deal_id.localeCompare(b.deal_id);
  });
  $("#count").textContent = `${num(rows.length)} deals · ${num(sum(rows,"orders"))} orders`;
  $("thead").innerHTML = "<tr>"+Object.entries(columns).map(([key,label])=>
    `<th aria-sort="${key!==sort?"none":direction===1?"ascending":"descending"}"><button data-sort="${key}">${label} ${key!==sort?"↕":direction===1?"↑":"↓"}</button></th>`).join("")+"</tr>";
  $("tbody").innerHTML = rows.slice(start,start+size).map(d=>`<tr>
    <td><button data-deal="${esc(d.deal_id)}">${esc(d.deal_title)}<small>${esc(d.deal_id)}</small></button></td>
    <td>${esc(d.merchant_name)}<small>${esc(d.merchant_id)}</small></td>
    <td>${esc(d.category)}</td><td>${badge(d)}</td><td>${num(d.orders)}</td><td>${d.pending}</td>
    <td>${usd(d.refunds)}</td><td>${d.flagged?usd(d.exposure):"—"}</td></tr>`).join("");
  $("#empty").hidden = !!rows.length;
  $("#pages").innerHTML = pages ? `<p>${num(start+1)}–${num(Math.min(start+size,rows.length))} of ${num(rows.length)}</p>
    <button data-page="1" ${page===1?"disabled":""}>First</button>
    <button data-page="${page-1}" ${page===1?"disabled":""}>Previous</button>
    ${page} / ${pages}
    <button data-page="${page+1}" ${page===pages?"disabled":""}>Next</button>
    <button data-page="${pages}" ${page===pages?"disabled":""}>Last</button>` : "";
}

function detail(d) {
  $("dialog div").innerHTML = `${badge(d)}<h1 id="title">${esc(d.deal_title)}</h1>
    <p>${esc(d.deal_id)} · ${esc(d.category)} · ${esc(d.country)}</p>
    <h3>${esc(d.merchant_name)} · ${esc(d.merchant_id)}</h3>
    <section>${metric("Orders",d.orders,d.pending+" open")}${metric("Refunds",usd(d.refunds),"Recorded amount")}
    ${d.flagged?metric("Historical exposure",usd(d.exposure),"Estimate")+
    metric("Open-order exposure",usd(d.pending*data.unit),"Included above"):""}</section>
    <h3>${data.standard.id} · ${d.flagged?"Breach":"Pass"}</h3>
    <p>${data.standard.name}. The source marks this Final Sale setting as ${d.flagged?"a mistake. The deal should be refundable":"correct"}.</p>
    <code>deals.csv<br>sale_policy = ${esc(d.sale_policy)}<br>is_final_sale_misconfigured = ${d.flagged}</code>
    <p>${d.flagged?`Estimated at the platform rate of about ${usd(data.unit)} per affected order. Open exposure overlaps historical exposure. Savings are unknown.`:"No exposure assigned under this standard."}</p>`;
  $("dialog").showModal();
}

function resetPage(){ page=1; render(); }
$("#filters").oninput = $("#size").onchange = resetPage;
$("#filters").onreset = () => queueMicrotask(resetPage);
$("#filters").onsubmit = e => e.preventDefault();
$("#view").onclick = e => {
  const button = e.target.closest("button");
  if (!button) return;
  const action = button.dataset;
  if (action.deal) return detail(data.deals.find(d=>d.deal_id===action.deal));
  if (action.key) {
    $(action.key==="category"?"#category":"#merchant").value = action.id;
    resetPage();
  }
  if (action.sort) {
    direction = sort===action.sort ? -direction : 1;
    sort=action.sort;
    resetPage();
    $(`[data-sort="${sort}"]`).focus({preventScroll:true});
  }
  if (action.page) {
    page=Number(action.page);
    render();
    $("#explorer").scrollIntoView();
  }
};
function navigate(){
  $("#back").hidden = !new URLSearchParams(location.search).has("tower");
  document.querySelectorAll("nav a:not(#back)").forEach(a=>a.toggleAttribute("aria-current",a.hash===(location.hash||"#overview")));
  if (location.hash==="#evidence") $("#evidence").open=true;
}
window.onhashchange=navigate;
try {
  const response=await fetch("/api/catalog");
  if (!response.ok) throw Error(response.status);
  data=await response.json();
  overview();
  render();
  $("#view").hidden=false;
  navigate();
  document.getElementById(location.hash.slice(1))?.scrollIntoView();
} catch(error) {
  console.error(error);
  $("#intro").textContent="Catalog unavailable. Reload to retry.";
}
