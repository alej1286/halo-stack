"""Paginas sueltas que se abren en el navegador."""

PAGINA_IMPORTAR = """<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Importar memoria</title>
<body style="font-family:system-ui;max-width:520px;margin:24px auto;padding:0 16px;background:#111;color:#eee">
<h2>Importar memoria a Halo Stack</h2>
<p>Elige la copia <b>.halo</b> que exportaste (o un <b>.zip</b> / <b>.db</b> viejo).</p>
<input id="f" type="file" accept=".halo,.zip,.db,application/zip,application/octet-stream" style="margin:12px 0">
<p>Si la copia es de otra PC, escribe la contraseña de tu bóveda (una copia .halo siempre restaura todo):<br>
<input type="text" name="username" autocomplete="username" value="Halo Stack - Bóveda" hidden>
<input id="k" type="password" autocomplete="current-password" style="font-size:16px;margin-top:6px;width:100%"></p>
<p><label><input type="radio" name="m" value="combinar" checked> <b>Combinar</b>: sumar a lo que ya hay
(sin duplicar)</label><br><br>
<label><input type="radio" name="m" value="reemplazar"> <b>Reemplazar</b>: dejar solo lo importado
(antes se guarda una copia de lo actual en la PC)</label></p>
<button id="b" style="font-size:18px;padding:10px 20px">Importar</button>
<pre id="r" style="white-space:pre-wrap;margin-top:16px"></pre>
<script>
b.onclick = async () => {
  if (!f.files.length) { r.textContent = 'Primero elige un archivo.'; return; }
  const modo = document.querySelector('input[name=m]:checked').value;
  if (modo === 'reemplazar' && !confirm('Se reemplaza toda la memoria actual. ¿Seguir?')) return;
  b.disabled = true; r.textContent = 'Subiendo ' + (f.files[0].size / 1e6).toFixed(1) + ' MB...';
  try {
    const h = k.value ? {'X-Clave-Boveda-B64': btoa(String.fromCharCode(...new TextEncoder().encode(k.value)))} : {};
    const res = await fetch(location.pathname + '?modo=' + modo, {method: 'POST', body: f.files[0], headers: h});
    const d = await res.json();
    r.textContent = res.ok ? 'Listo. Ya puedes volver a la app.\n\n' + JSON.stringify(d, null, 1)
                           : 'No se pudo: ' + (d.detail || JSON.stringify(d));
  } catch (e) { r.textContent = 'Error: ' + e; }
};
</script></body></html>"""

PAGINA_PLAID = """<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Halo - tus bancos</title>
<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:680px;margin:40px auto;padding:0 16px}
input,select{width:100%;padding:8px;margin:4px 0 10px;background:#222;color:#eee;border:1px solid #444;border-radius:6px}
button{padding:10px 16px;border:0;border-radius:8px;background:#2e7d6b;color:#fff;font-size:15px;cursor:pointer}
button.gris{background:#444}.ok{color:#5f5}.mal{color:#f77}.caja{background:#1b1b1b;padding:14px;border-radius:10px;margin:14px 0}
small{color:#999}</style>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script></head><body>
<h2>Tus bancos para Halo (solo lectura)</h2>
<p><small>Halo solo lee saldos y movimientos. No mueve dinero ni paga nada. Las llaves y los accesos se guardan
solo en esta PC.</small></p>
<div class="caja" id="llaves"><b>1. Llaves de Plaid</b><br><small>En dashboard.plaid.com: Developers &gt; Keys.</small>
<label>Client ID</label><input id="cid" autocomplete="off" spellcheck="false">
<label>Secret (el de Production)</label><input id="sec" type="password" autocomplete="new-password">
<label>Entorno</label><select id="ent"><option value="production">Production (tus bancos de verdad)</option>
<option value="sandbox">Sandbox (bancos de prueba)</option></select>
<button onclick="guardar()">Guardar llaves</button> <span id="m1"></span></div>
<div class="caja"><b>2. Bancos conectados</b><div id="bancos"><small>Cargando...</small></div><br>
<button onclick="conectar()">Conectar un banco</button> <span id="m2"></span></div>
<script>
const $=id=>document.getElementById(id);
async function api(r,d){const x=await fetch(r,d?{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify(d)}:{});return x.json()}
function pintar(e){
 if(e.configurado){$('llaves').querySelector('b').textContent='1. Llaves de Plaid: listas ('+e.entorno+')';}
 const b=e.bancos||[];
 $('bancos').innerHTML=b.length?b.map(x=>'<p><b>'+x.banco+'</b> - '+x.cuentas.join(', ')+'<br><small>'+x.movimientos+
  ' movimientos, actualizado '+(x.actualizado||'-')+'</small> <button class="gris" onclick="quitar(\\''+x.id+'\\',\\''+
  x.banco.replace(/'/g,'')+'\\')">Quitar</button></p>').join(''):'<small>Ninguno todavia.</small>';}
async function cargar(){pintar(await api('/plaid/estado'))}
async function guardar(){$('m1').textContent='Probando...';
 const r=await api('/plaid/llaves',{client_id:$('cid').value,secret:$('sec').value,entorno:$('ent').value});
 $('sec').value='';
 if(r.ok){$('m1').innerHTML='<span class=ok>Listo, Plaid acepto las llaves.</span>';pintar(r)}
 else $('m1').innerHTML='<span class=mal>'+r.error+'</span>'}
async function conectar(){$('m2').textContent='Abriendo Plaid...';
 const t=await api('/plaid/link_token',{});
 if(!t.link_token){$('m2').innerHTML='<span class=mal>'+(t.error||'No se pudo abrir Plaid')+'</span>';return}
 Plaid.create({token:t.link_token,
  onSuccess:async(pt,meta)=>{$('m2').textContent='Conectando '+((meta.institution||{}).name||'')+'...';
   const r=await api('/plaid/conectar',{public_token:pt,banco:(meta.institution||{}).name||''});
   $('m2').innerHTML=r.ok?'<span class=ok>Conectado. Ya puedes preguntarle a Halo por tus cuentas.</span>'
    :'<span class=mal>'+r.error+'</span>';if(r.ok)pintar(r)},
  onExit:(err)=>{$('m2').textContent=err?'Plaid se cerro: '+(err.display_message||err.error_message||''):''}}).open()}
async function quitar(id,nombre){if(!confirm('¿Desconectar '+nombre+' de Halo? Se borran sus datos de esta PC.'))return;
 pintar(await api('/plaid/quitar',{id}))}
cargar();
</script></body></html>"""
