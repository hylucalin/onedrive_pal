'use strict';
// Fictional, deterministic demo data. No filesystem inventory or account access.
window.OneDrivePalDemo = (() => {
  const GiB = 1024 ** 3;
  const definitions = [
    ['Coastal research', 120, 88, 34, 7500],
    ['Photo archive', 96, 74, 32, 8000],
    ['Field notes', 54, 47, 19, 4200],
    ['Design studio', 48, 39, 14, 2700],
    ['Reading library', 42, 38.2, 12.6, 2280],
  ];
  function group(path, total, available, cache, files) {
    const availableFiles = Math.round(files * available / total);
    return {path, total_bytes:total*GiB, available_bytes:available*GiB,
      visible_available_bytes:(available-cache)*GiB, cache_bytes:cache*GiB,
      remaining_bytes:(total-available)*GiB, files, available_files:availableFiles,
      online_files:files-availableFiles, cache_files:Math.round(files*cache/total),
      progress_percent:100*available/total, rate_bytes_per_second:45*1024**2,
      eta_reason:'observed', eta_seconds:(total-available)*GiB/(45*1024**2),
      observation_seconds:300};
  }
  function monitor() {
    const now = Date.now()/1000;
    const groups = Object.fromEntries(definitions.map(row => [row[0],group(...row)]));
    const all = group('',360,286.2,111.6,24680);
    for (const key of ['available_files','online_files','cache_files']) {
      all[key] = Object.values(groups).reduce((sum,g)=>sum+g[key],0);
    }
    groups[''] = all;
    const recent = [
      ['Coastal research/Seabird survey/shoreline-mosaic.tif',2.4,'completed','cache'],
      ['Photo archive/Golden hour/tide-pools.jpg',0.018,'completed','visible'],
      ['Design studio/Ocean atlas/cover-study.psd',0.48,'completed','visible'],
      ['Field notes/Station seven/water-samples.csv',0.003,'completed','cache'],
      ['Reading library/Marine ecology/field-guide.pdf',0.075,'completed','visible'],
    ].map(([path,size,kind,source],i)=>({path,bytes:size*GiB,kind,source,at:now-i*11}));
    const history = Array.from({length:31},(_,i)=>({at:now-600+i*20,
      groups:{'':{available_bytes:(260+26.2*i/30)*GiB}}}));
    const materialisation = {progress_percent:48.5, visible_bytes:174.6*GiB,
      total_bytes:360*GiB, cache_only_bytes:111.6*GiB, files:186,bytes:8.4*GiB,
      partial_allocation_bytes:0,incomplete:false,baseline:false,
      folders:[{path:'Coastal research/Seabird survey',files:124,bytes:6.2*GiB,
        partial_allocation_bytes:0,progress_percent:73.3,last_change_at:now-2},
        {path:'Design studio/Ocean atlas',files:62,bytes:2.2*GiB,
        partial_allocation_bytes:0,progress_percent:81.2,last_change_at:now-8}],
      recent:recent.slice(0,2).map(r=>({...r,kind:'materialised',from_cache:true}))};
    return {root:'/Demo/OneDrive',focus:'',now,interval_seconds:15,scanning:false,last_error:null,
      staging:{bytes:1.4*GiB,rate_bytes_per_second:38*1024**2,files:2,
        items:[{id:'sample-a',bytes:0.9*GiB},{id:'sample-b',bytes:0.5*GiB}]},
      snapshot:{scanned_at:now,scan_seconds:2.8,groups,recent,history,materialisation,
        disk:{total:1024*GiB,used:612*GiB,free:412*GiB},error_count:0,errors:[],
        changes:{completed_files:42,added:0,removed:0,changed:0,evicted:0}}};
  }
  function copy() {
    const now = Date.now()/1000;
    return {source:'/Demo/OneDrive/Coastal research',destination:'/Demo/Backup/Coastal research',
      status:'running',phase:'copying',updated_at:now,seconds_without_progress:0,
      total_bytes:120*GiB,completed_bytes:82*GiB,completed_files:2194,total_files:3200,
      copied_bytes:18.4*GiB,write_rate_bytes_per_second:64*1024**2,skipped:27,failures:0,
      current_path:'Seabird survey/shoreline-mosaic.tif',current_bytes:1.1*GiB,
      current_total_bytes:2.4*GiB,active_files:[],log:'/Demo/copy/events.jsonl'};
  }
  return {monitor,copy};
})();
