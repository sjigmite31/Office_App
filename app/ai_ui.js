/* Selected-file AI extraction with an explicit staff review step. */
async function aiConnection(){
 if(!['127.0.0.1','localhost','[::1]'].includes(location.hostname)){toast('On P2 open http://127.0.0.1:8765 and sign in as ADMIN to configure the key.');return}
 try{
  const cfg=await api('/api/business/ai-config');
  const d=showForm('AI extraction connection',inputField('key',cfg.configured?'Replace API key (blank keeps saved key)':'OpenAI API key','','password')+inputField('model','Model ID',cfg.model)+inputField('daily_limit','Maximum AI attempts per day',cfg.daily_limit,'number')+inputField('remove','Remove saved key',false,'checkbox'),async v=>{await api('/api/business/ai-config',v);toast('AI connection settings saved')},'Enter your saved key here privately on P2. It is encrypted for the Windows account running SERVER and is never sent to other office PCs. AI requests send only the report or maker source files you select to OpenAI. Start with the 20-request daily pilot limit; this is a request-count limit, not a dollar limit.');
  const key=d.querySelector('[name=key]');key.autocomplete='new-password';key.spellcheck=false;
  d.querySelector('.actions').insertAdjacentHTML('afterbegin','<button type="button" class="secondary" id="aiTest">Test saved connection</button>');
  d.querySelector('#aiTest').onclick=async e=>{e.target.disabled=true;try{const r=await api('/api/business/ai-test',{});d.querySelector('.formError').textContent=r.message}catch(x){d.querySelector('.formError').textContent=x.message}finally{e.target.disabled=false}};
 }catch(e){toast(e.message)}
}

function aiInstallReport(d,c){
 const input=d.querySelector('[name=report_files]');input.accept='.pdf,.jpg,.jpeg,.png,.docx';
 d.querySelector('.actions').insertAdjacentHTML('afterbegin','<button type="button" class="secondary" id="extractReport">Extract Data Bank fields with AI</button>');
 input.addEventListener('change',()=>{d._aiExtractionId='';d._aiRequest=null;d._aiJob=null});
 d.querySelector('#extractReport').onclick=()=>aiExtractReport(d,c);
}

async function aiExtractReport(d,c){
 if(!d.querySelector('[name=report_files]').files.length)return toast('Choose the completed report PDF, screenshots, or Word screenshot report first.');
 const files=Array.from(d.querySelector('[name=report_files]').files);
 if(files.length>20||files.some(f=>f.size>15000000)||files.reduce((a,f)=>a+f.size,0)>20000000)return toast('Use up to 20 report files: 15 MB each and 20 MB total.');
 const consent=document.createElement('dialog');consent.innerHTML=`<h2>Extract this completed report</h2><p><b>${esc(c.customer)}</b><br>${esc(c.bank)}<br>${esc(c.address)}</p><p>Send the following files to OpenAI for a paid extraction:</p><ul>${files.map(f=>`<li>${esc(f.name)}</li>`).join('')}</ul><p>Upload completed report files only. Supporting legal documents and all site photos are not needed for this Data Bank pilot. No case, MIS or billing values will be changed automatically.</p><label><input type="checkbox" id="aiConsent" style="width:auto"> I confirm these files belong to this case and may be sent to OpenAI.</label><p id="aiProgress"></p><p><button id="aiStart">Extract and review</button> <button class="secondary" id="aiCancel">Close</button></p>`;
 document.body.append(consent);consent.showModal();consent.querySelector('#aiCancel').onclick=()=>consent.close();consent.onclose=()=>consent.remove();
 consent.querySelector('#aiStart').onclick=async e=>{
  if(!consent.querySelector('#aiConsent').checked)return toast('Confirm the selected case and report files first.');
  e.target.disabled=true;const progress=consent.querySelector('#aiProgress');progress.textContent='Preparing selected report files…';
  try{
   let id=d._aiJob;
   if(!id){const upload=[];for(const f of files)upload.push({name:f.name,data:await data64(f)});d._aiRequest=d._aiRequest||uid();const r=await api('/api/business/ai-extract',{case_id:c.id,case_version:c.version,files:upload,request_id:d._aiRequest,consent:true});id=r.id;d._aiJob=id;}
   progress.textContent='Extraction is running. You can close this window and reopen extraction for the same files to check its result. No automatic API retry is made.';
   for(let i=0;i<310&&consent.isConnected;i++){
    const job=await api('/api/business/ai-job?id='+encodeURIComponent(id));
    if(job.status==='completed'){consent.close();aiReview(d,c,job,files);return}
    if(job.status==='error')throw Error(job.error||'Extraction failed');
    await new Promise(resolve=>setTimeout(resolve,2000));
   }
  }catch(x){progress.textContent=x.message+' If the attempt failed, check OpenAI Usage before selecting files again for a new attempt.'}finally{if(e.target.isConnected)e.target.disabled=false}
 };
}

function aiReview(d,c,job,files){
 const labels={customer:'Report customer',bank:'Report bank',lan:'Report application / LAN',address:'Report address',location:'Report location',report_date:'Report date',submitted_date:'Bank submission date',sublocation:'Sub-location',carpet_area:'Carpet area',builtup_area:'Built-up / saleable area',rate_sft:'Rate per sq ft',land_area:'Land area',land_rate:'Land rate per sq ft',latitude:'Latitude',longitude:'Longitude',remarks:'Report remarks'};
 const review=document.createElement('dialog');review.style.width='min(1150px,96vw)';const urls=files.map(f=>URL.createObjectURL(f));
 review.innerHTML=`<h2>Verify extracted Data Bank fields</h2><p>Selected case: <b>${esc(c.customer)}</b> · ${esc(c.bank)}<br>${esc(c.address)}</p><p>Compare the source and evidence with the report. Tick only verified fields. Nothing is selected automatically. Customer, bank, LAN, address and location are comparison fields; correct Allocation separately if needed.</p><p>${files.map((f,i)=>`<a target="_blank" rel="noopener" href="${urls[i]}">${esc(f.name)}</a>`).join(' · ')}</p><div class="error">${job.result.warnings.length?job.result.warnings.map(esc).join('<br>'):'No AI warnings reported. Staff verification is still required.'}</div><div class="scroll"><table><tr><th>Use</th><th>Field</th><th>Value to verify / correct</th><th>Source and evidence</th><th>Status</th></tr>${Object.entries(labels).map(([k,label])=>{const f=job.result.fields[k],editable=!!d.querySelector('[name="'+k+'"]');return `<tr><td>${editable?`<input style="width:auto" type="checkbox" data-ai-use="${k}">`:'Compare'}</td><td>${esc(label)}</td><td>${editable?`<textarea data-ai-value="${k}">${esc(f.value)}</textarea>`:esc(f.value||'Not found')}</td><td>${esc(f.source)}<br>${esc(f.evidence)}</td><td>${esc(f.status)}</td></tr>`}).join('')}</table></div><p class="muted">Model ${esc(job.model)} · Input tokens ${esc(job.usage?.input_tokens||0)} · Output tokens ${esc(job.usage?.output_tokens||0)}. This is not a new valuation or fee calculation.</p><label><input style="width:auto" type="checkbox" id="aiIdentity"> I verified the report customer and property match the selected case.</label><p id="aiReviewError"></p><p><button id="aiApply">Use selected verified fields in form</button> <button class="secondary" id="aiCloseReview">Cancel</button></p>`;
 document.body.append(review);review.showModal();review.querySelector('#aiCloseReview').onclick=()=>review.close();review.onclose=()=>{urls.forEach(u=>URL.revokeObjectURL(u));review.remove()};
 review.querySelector('#aiApply').onclick=async e=>{
  e.target.disabled=true;
  try{
   const values={};review.querySelectorAll('[data-ai-use]:checked').forEach(x=>values[x.dataset.aiUse]=review.querySelector('[data-ai-value="'+x.dataset.aiUse+'"]').value);
   const r=await api('/api/business/ai-review',{id:job.id,identity_confirmed:review.querySelector('#aiIdentity').checked,values});
   for(const [k,v] of Object.entries(r.values))d.querySelector('[name="'+k+'"]').value=v;
   d._aiExtractionId=r.id;review.close();toast('Verified fields copied into the form. Check dates and save the final report normally.');
  }catch(x){review.querySelector('#aiReviewError').textContent=x.message}finally{e.target.disabled=false}
 };
}

async function aiSampleReport(){
 const d=document.createElement('dialog');d.innerHTML=`<h2>Test sample report</h2><p>For completed historical reports that have no Allocation case. Results stay in sample history only; no Allocation, engineer assignment, MIS, Data Bank or billing entry is created.</p><div class="grid">${inputField('sample_name','Sample customer / label')}${inputField('sample_bank','Bank name','ICICI Bank')}<div class="full"><label>Completed report PDF, screenshots or screenshot Word report</label><input name="sample_files" type="file" accept=".pdf,.jpg,.jpeg,.png,.docx" multiple></div></div><p>For Sagar, select the completed <b>sample case - ICICI bank - SS.docx</b> file from your extracted case folder. Do not select the whole ZIP or all supporting photos/documents.</p><label><input style="width:auto" type="checkbox" id="sampleConsent"> Send only these selected report files to OpenAI for a paid extraction test.</label><p id="sampleProgress"></p><p><button id="runSample">Run sample extraction</button> <button class="secondary" id="closeSample">Close</button></p>`;
 document.body.append(d);d.showModal();d.onclose=()=>d.remove();d.querySelector('#closeSample').onclick=()=>d.close();d._request=uid();
 d.querySelectorAll('[name]').forEach(el=>el.addEventListener('change',()=>d._request=uid()));
 d.querySelector('#runSample').onclick=async e=>{
  const p=d.querySelector('#sampleProgress');e.target.disabled=true;
  try{
   if(!d.querySelector('#sampleConsent').checked)throw Error('Confirm sending the selected report files first.');
   const files=Array.from(d.querySelector('[name=sample_files]').files);
   if(!files.length||files.length>20||files.some(f=>f.size>15000000)||files.reduce((a,f)=>a+f.size,0)>20000000)throw Error('Choose 1-20 completed report files: 15 MB each and 20 MB total.');
   p.textContent='Preparing selected files…';const upload=[];for(const f of files)upload.push({name:f.name,data:await data64(f)});
   const r=await api('/api/business/ai-sample',{sample_name:d.querySelector('[name=sample_name]').value,sample_bank:d.querySelector('[name=sample_bank]').value,files:upload,request_id:d._request,consent:true});
   d.close();aiSampleResult(r.id);
  }catch(x){p.textContent=x.message}finally{e.target.disabled=false}
 };
}

async function aiSampleHistory(){
 try{
  const jobs=await api('/api/business/ai-samples');const d=document.createElement('dialog');d.style.width='min(1000px,96vw)';
  d.innerHTML=`<h2>Sample extraction history</h2><p>Sample results are separate from your operational records. Opening a result does not send another API request.</p><div class="scroll"><table><tr><th>Sample</th><th>Bank</th><th>Started</th><th>Status</th><th></th></tr>${jobs.map(j=>`<tr><td>${esc(j.customer)}</td><td>${esc(j.bank)}</td><td>${esc(new Date(j.at).toLocaleString('en-IN'))}</td><td>${esc(j.status)}</td><td><button data-sample-job="${esc(j.id)}">Open result</button></td></tr>`).join('')||'<tr><td colspan="5">No samples tested yet.</td></tr>'}</table></div><p><button id="closeSampleHistory">Close</button></p>`;
  document.body.append(d);d.showModal();d.onclose=()=>d.remove();d.querySelector('#closeSampleHistory').onclick=()=>d.close();d.querySelectorAll('[data-sample-job]').forEach(b=>b.onclick=()=>{d.close();aiSampleResult(b.dataset.sampleJob)});
 }catch(e){toast(e.message)}
}

async function aiSampleResult(id){
 const d=document.createElement('dialog');d.style.width='min(1150px,96vw)';d.innerHTML='<h2>Sample extraction result</h2><p id="sampleResultProgress">Loading…</p><div id="sampleResultBody"></div><p><button id="closeSampleResult">Close</button></p>';
 document.body.append(d);d.showModal();d.onclose=()=>d.remove();d.querySelector('#closeSampleResult').onclick=()=>d.close();
 try{
  for(let i=0;i<310&&d.isConnected;i++){
   const job=await api('/api/business/ai-job?id='+encodeURIComponent(id));if(!d.isConnected)return;
   if(job.mode!=='sample')throw Error('This result is not a sample test.');
   if(job.status==='error')throw Error(job.error||'Extraction failed. Check OpenAI Usage before starting a new test.');
   if(job.status==='completed'){
    d.querySelector('#sampleResultProgress').textContent='Test result only. No Allocation, engineer assignment, MIS, Data Bank or billing entry was created.';
    const labels={customer:'Customer',bank:'Bank',lan:'Application / LAN',address:'Property address',location:'Location',sublocation:'Sub-location',report_date:'Report date',submitted_date:'Bank submission date',carpet_area:'Carpet area (sq ft)',builtup_area:'Built-up / saleable area (sq ft)',rate_sft:'Rate per sq ft',land_area:'Land area (sq ft)',land_rate:'Land rate per sq ft',latitude:'Latitude',longitude:'Longitude',remarks:'Report remarks'};
    d.querySelector('#sampleResultBody').innerHTML=`<p><b>${esc(job.customer)}</b> · ${esc(job.bank)}</p><p>Compare these suggestions with the original report. Conflicting or missing values require verification.</p><p>${job.result.warnings.map(esc).join('<br>')||'No AI warnings reported.'}</p><div class="scroll"><table><tr><th>Field</th><th>Extracted value</th><th>Source and evidence</th><th>Status</th></tr>${Object.entries(labels).map(([k,label])=>{const f=job.result.fields[k];return `<tr><td>${esc(label)}</td><td style="white-space:pre-wrap">${esc(f.value||'Not confirmed')}</td><td>${esc(f.source)}<br>${esc(f.evidence)}</td><td>${esc(f.status)}</td></tr>`}).join('')}</table></div><p class="muted">Model ${esc(job.model)} · Input tokens ${esc(job.usage?.input_tokens||0)} · Output tokens ${esc(job.usage?.output_tokens||0)}.</p>`;
    return;
   }
   d.querySelector('#sampleResultProgress').textContent='Sample extraction is running. You may close this window and reopen the result from Sample extraction history. No automatic paid retry is made.';
   await new Promise(resolve=>setTimeout(resolve,2000));
  }
 }catch(x){if(d.isConnected)d.querySelector('#sampleResultProgress').textContent=x.message}
}
