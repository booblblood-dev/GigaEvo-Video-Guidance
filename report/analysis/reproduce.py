"""Recompute the manuscript results from the archived CSV records.

Run with python -B report/analysis/reproduce.py. By default compare a new
temporary build with the archived numerical results, charts and table rows.
Use --out NEW_DIRECTORY to keep a separate copy of the generated files.
"""
from pathlib import Path
from statistics import mean
from collections import Counter, defaultdict
from itertools import product
import csv, hashlib, json, math, random
import argparse
from tempfile import TemporaryDirectory
if not __debug__:
    raise RuntimeError("Run with Python assertions enabled")
BASE = Path(__file__).resolve().parent
LATEX = BASE.parent / "latex"
def data(name):
    with (BASE/'data'/(name+'.csv')).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def fmt(n):return f'{n:.2f}'
def avg(x):return round(mean(x),6)
def wins(grp):return sum(int(q['success']) for q in grp)
def gt0(x):return int(x or 0)>0
def contact(r):
    return int(gt0(r['grasp_and_tool_cube_ticks']))
def direct(r):return int(gt0(r['robot_cube_ticks']))
def strict(r):return int(r['success']=='1' and contact(r) and not direct(r))
def drop(r):return int(float(r['cube_z_m'])<0)
def grasp(r):return int(gt0(r['tool_grasp_ticks']))
def count(grp,test):return sum(test(r) for r in grp)
S=(3107,5197,7901)
TASKS=('tool','peg')
conditions={'kling':('standard','startup'),'minimax':('standard','startup','edit','frame','joint')}
names={'standard':'Standard GigaEvo','startup':'One video at startup','edit':'Failed-rollout editing',
       'frame':'Post-mutation frame','joint':'Joint prompt and code'}
def key(c,m,t,s):return f'{c}-{m}-{t}-{s}'
def runs(c,m,t):return [key(c,m,t,s) for s in S]
def select(a,**kw):return [r for r in a if all(r[x]==str(y) for x,y in kw.items())]
def index(a,cols):
    out={}
    for r in a:
        k=tuple(r[i] for i in cols.split())
        assert k not in out
        out[k]=r
    return out
search={r['run']:r for r in data('searches')}
dev=data('development')
final=data('final')
fresh=data('transfer')
curves=data('curves')
edits=data('mutations')
costs=data('costs')
clips=data('clips')
kclips=data('kling')
dc=index(dev,'run step scene')
fc=index(final,'run scene')
tc=index(fresh,'run scene')
cost_index=index(costs,'run stage step')
def charge(k,phase,step):
    return int(cost_index.get((k,phase,str(step)),{}).get('episodes',0))
def group(c,m,t,split='heldout'):
    keys=set(runs(c,m,t))
    if split=='fresh':return [r for r in fresh if r['run'] in keys]
    return [r for r in final if r['run'] in keys and r['stage']==split]
def score(k,st):
    if st=='fresh':return wins(select(fresh,run=k))
    return wins(select(final,run=k,stage=st))
def plot_values(k,budget):
    return max(float(r['best_dev']) for r in curves if r['run']==k and int(r['simulations'])<=budget)
def ledger():
    assert len(search)==42 and len(edits)==252
    assert len(dev)==2900 and len(final)==1260 and len(fresh)==600
    assert len(set(q['selected_sha256'] for q in search.values()))==42
    assert len(clips)==len({r['output_sha256'] for r in clips})==61
    assert len(select(edits,status='no_child'))==4
    assert len(select(edits,exposure='paired'))==96
    cnt={stage:sum(int(r['episodes']) for r in costs if r['stage']==stage) for stage in sorted({r['stage'] for r in costs})}
    assert sum(cnt.values())==6972
    for s,k in search.items():
        assert int(k['attempts'])==6 and int(k['heldout_count'])==20
        assert score(s,'heldout')==int(k['heldout_wins'])
        assert score(s,'validation')==round(float(k['validation'])*10)
        assert wins(select(dev,run=s,step=k['selected_step']))==round(10*float(k['selected_dev']))
        assert int(k['generations'])==len(select(clips,run=s))
        assert int(k['paired_exposures'])==len(select(edits,run=s,exposure='paired'))
        base=8100 if '-tool-' in s else 7100
        assert sorted(int(r['scene']) for r in select(final,stage='heldout',run=s))==list(range(base+200,base+220))
        assert sorted(int(r['scene']) for r in select(final,stage='validation',run=s))==list(range(base+100,base+110))
        assert {int(r['scene']) for r in select(dev,run=s)}==set(range(base,base+10))
        assert wins(select(dev,run=s,step=0))==0
        n=best=0
        for r in select(curves,run=s):
            if r['point'] not in ['origin','closed']:
                i=int(r['step'])
                n+=charge(s,'trial',i)+charge(s,'development',i)
                best=max(best,wins(select(dev,run=s,step=i)))
                assert n==int(r['simulations']), (s,i,n,r['simulations'])
                assert round(10*float(r['best_dev']))==best
                n+=charge(s,'recheck',i)
                assert n==int(r['selection_simulations'])
        assert n==int(select(curves,run=s,point='closed')[0]['simulations'])
    for row in fresh:
        assert row['candidate_sha256']==search[row['run']]['selected_sha256']
    for frame in data('frames'):
        assert hashlib.sha256((LATEX/'assets'/frame['file']).read_bytes()).hexdigest()==frame['png_sha256']
    return cnt
def conditions_report():
    out={}
    for c,groups in conditions.items():
        out[c]={}
        for m in groups:
            ks=runs(c,m,'tool')+runs(c,m,'peg')
            shot=[q for q in clips if q['run'] in ks]
            tab={'n_clips':len(shot),'n_displays':sum(int(q['display_count']) for q in shot),
                 'n_children':sum(int(search[k]['children']) for k in ks),
                 'wall_min_all':avg(float(search[k]['all_wall_s'])/60 for k in ks)}
            for t in TASKS:
                keys=runs(c,m,t)
                ep=group(c,m,t)
                sums=[score(k,'heldout') for k in keys]
                v={'validation':[score(k,'validation') for k in keys],
                   'first_edit':[wins(select(dev,run=k,step=1)) for k in keys],
                   'peak':[round(10*float(search[k]['best_dev'])) for k in keys],
                   'chosen_dev':[round(10*float(search[k]['selected_dev'])) for k in keys],
                   'heldout':sums,'total':sum(sums),'rate_pct':round(100*sum(sums)/60,5)}
                if t=='tool':
                    v.update(strict=count(ep,strict),grasp=count(ep,grasp),contact=count(ep,contact),direct=count(ep,direct),falls=count(ep,drop))
                else:
                    for part in ('peg_grasp','peg_box','peg_in_channel'):
                        v[part]=sum(gt0(q[part+'_ticks']) for q in ep)
                    v['peak_depth_mm']=1000*max(float(q['peg_max_depth_in_channel_m'] or 0.) for q in ep)
                    v['entries_with_grasp']=sum(gt0(q['peg_in_channel_ticks']) and gt0(q['peg_grasp_ticks']) for q in ep)
                    assert v['entries_with_grasp']==v['peg_in_channel']
                tab[t]=v
            if c=='kling':
                w={z:mean(mean(float(search[k][z]) for k in runs(c,m,t) if not k.endswith('tool-7901')) for t in TASKS)/60 for z in ('search_wall_s','all_wall_s')}
                tab['uninterrupted_task_weighted_min']=w
                tab['observed_at_108']=[round(10*plot_values(k,108)) for k in runs(c,m,'tool')]
            out[c][m]=tab
    return out
def differences(c,m,t):
    return [score(a,'heldout')-score(b,'heldout') for a,b in zip(runs(c,m,t),runs(c,'standard',t))]
def primary():
    both={t:differences('kling','startup',t) for t in TASKS}
    full=5*mean(mean(a) for a in both.values())
    reduced=5*mean([mean(both['tool'][:2]),mean(both['peg'])])
    min_budget=min(int(r['simulations']) for r in curves if r['point']=='closed' and r['run'].startswith('kling-'))
    assert min_budget==108 and both=={'tool':[2,2,3],'peg':[0,0,0]}
    return dict(paired_gaps_in_counts=both,task_balanced_pp=full,excluding_interruption_pp=reduced,simulator_budget=min_budget)
def boot(differences):
    # Pre-specified resampling of scene IDs. Each draw preserves all six outcomes.
    rng=random.Random(2026122401)
    vals=sorted(sum(rng.choices(differences,k=100)) for _ in range(20000))
    def quant(q):
        z=q*(len(vals)-1)
        lo=math.floor(z)
        return (vals[lo]+(z-lo)*(vals[lo+1]-vals[lo]))/3
    return [round(quant(.025),6),round(quant(.975),6)]
def paired(source,ids,fun=lambda q:int(q['success'])):
    blocks={c:[[fun(source[key('kling',c,'tool',s),scene]) for s in S] for scene in ids] for c in ('standard','startup')}
    a,b=blocks.values()
    hist={k:dict(sorted(Counter(''.join(map(str,v)) for v in m).items())) for k,m in blocks.items()}
    y=[sum(x) for x in a]; z=[sum(x) for x in b]
    gr=lambda d:[sum(x>=j for x in d) for j in (1,2,3)]
    p=[{'standard':sum(x[i] for x in a),'startup':sum(x[i] for x in b),
        'gain':sum(v[i]>u[i] for u,v in zip(a,b)), 'loss':sum(v[i]<u[i] for u,v in zip(a,b))} for i in range(3)]
    stats=dict(standard=sum(y),startup=sum(z),standard_thresholds=gr(y),startup_thresholds=gr(z),
               net_pp=(sum(z)-sum(y))*100/(len(ids)*3),seed_pairs=p,patterns=hist,
               threshold_gains=[sum(v>=k>u for u,v in zip(y,z)) for k in (1,2,3)],
               threshold_losses=[sum(u>=k>v for u,v in zip(y,z)) for k in (1,2,3)])
    if len(ids)==100:stats['scene_bootstrap95_pp']=boot([v-u for u,v in zip(y,z)])
    subsets={}
    for name,c1,c2 in [('both',True,True),('startup_only',False,True),('standard_only',True,False),('neither',False,False)]:
        subset=[(i,j) for i,j in zip(y,z) if bool(i)==c1 and bool(j)==c2]
        subsets[name]=dict(scenes=len(subset),standard=sum(i for i,j in subset),startup=sum(j for i,j in subset))
    stats['by_coverage']=subsets
    return stats,blocks
def extension():
    ids=[str(i) for i in random.Random(20261224).sample(range(10000000,2147483647),100)]
    assert {q['scene'] for q in fresh}==set(ids)
    assert len({q['initial_rgb'] for q in fresh})==100
    assert {q['initial_rgb'] for q in fresh}.isdisjoint(q['initial_rgb_hash'] for q in data('splits'))
    for i,x in enumerate(ids):
        a=select(fresh,scene=x)
        assert len(a)==6 and len({q['initial_rgb'] for q in a})==1 and {q['position'] for q in a}=={str(i+1)}
    old=[str(x) for x in range(8300,8320)]
    orig,_=paired(fc,old)
    orig_filter,_=paired(fc,old,strict)
    full,blocks=paired(tc,ids)
    filtered,_=paired(tc,ids,strict)
    assert (full['standard'],full['startup'])==(122,157)
    assert (orig['standard'],orig['startup'])==(21,28)
    assert full['scene_bootstrap95_pp']==[5.666667,18.0]
    full['omit_one_seed_pp']={str(s):mean(p['startup']-p['standard'] for j,p in enumerate(full['seed_pairs']) if j!=i) for i,s in enumerate(S)}
    assert list(full['omit_one_seed_pp'].values())==[20,5.5,9.5]
    assert full['by_coverage']['both']==dict(scenes=62,standard=113,startup=134)
    assert full['by_coverage']['startup_only']==dict(scenes=13,standard=0,startup=23)
    assert full['by_coverage']['standard_only']==dict(scenes=9,standard=9,startup=0)
    assert full['patterns']['startup']=={'000':25,'010':10,'011':48,'111':17}
    assert [sum(t[k] for t in full['seed_pairs']) for k in ('gain','loss')]==[58,23]
    by_distance=sorted(ids,key=lambda x:(float(tc[key('kling','standard','tool',3107),x]['cube_base_initial_xy_m']),int(x)))
    cut=[x for x in by_distance if float(tc[key('kling','standard','tool',3107),x]['cube_base_initial_xy_m'])>=.837575]
    near=[x for x in by_distance if x not in cut]
    subgroups={n:paired(tc,seq)[0] for n,seq in [('near_half',by_distance[:50]),('far_half',by_distance[50:]),('near',near),('far',cut)]}
    arms=['standard','startup']
    pairs=[[tc[key('kling',m,'tool',s),scene] for m in arms] for s in S for scene in ids]
    common=[p for p in pairs if all(map(contact,p))]
    other=[p for p in pairs if not all(map(contact,p))]
    def describe(qs):
        return {'pairs':len(qs),'wins':[wins([v[i] for v in qs]) for i in (0,1)],
                'strict':[count([v[i] for v in qs],strict) for i in (0,1)]}
    joint={name:describe(qs) for name,qs in [('common_contact',common),('others',other)]}
    assert joint['common_contact']=={'pairs':183,'wins':[111,146],'strict':[105,137]}
    detail={}
    for m in arms:
        subset=group('kling',m,'tool','fresh')
        for s in list(S)+['total']:
            a=subset if s=='total' else select(subset,run=key('kling',m,'tool',s))
            detail[m+'-'+str(s)]=dict(n=len(a),grips=count(a,grasp),held_contact=count(a,contact),
                direct=count(a,direct),strict=count(a,strict),falls=count(a,drop),wins=wins(a),
                wins_with_contact=sum(r['success']=='1' and contact(r) for r in a))
    both=[p for p in pairs if all(q['success']=='1' for q in p)]
    times=dict(n_both=len(both),both_mean_s=[avg(int(p[i]['steps'])/20 for p in both) for i in range(2)],
         all_capped_mean_s=[avg(int(p[i]['steps'])/20 for p in pairs) for i in range(2)])
    return dict(original=orig,original_strict=orig_filter,fresh=full,fresh_strict=filtered,
                distance=subgroups,posthoc=joint,contact=detail,times=times),blocks,ids
def costs_report():
    kk=[r for r in kclips if r['pilot']=='False']
    assert len(kk)==6 and all(q['strategy_before_code']=='True' and q['same_session']=='True' for q in kk)
    assert len({q['start_sha256'] for q in data('starts')})==2
    p=data('prompts')
    return {'scored_USD':sum(float(q['cost_total_usd']) for q in kk),
            'including_pilots_USD':sum(float(q['cost_total_usd']) for q in kclips),
            'prompt_s':avg(float(q['writer_s']) for q in kk),'video_s':avg(float(q['fal_s']) for q in kk),
            'plan_s':avg(float(q['plan_raw_s']) for q in kk),
            'kling_ssim':avg(float(q['kling_ssim']) for q in data('starts')),
            'h3_ssim':avg(float(q['h3_ssim']) for q in data('starts')),
            'revisions_tested':len(select(p,testing='True')), 'revisions_accepted':len(select(p,changed='True')),
            'reused_revisions':len(select(p,reused_selected='True'))}
def trace():
    run='kling-startup-tool-5197'
    out={}
    for i in range(7):
        a=select(dev,run=run,step=i)
        d=select(a,scene='8101')[0]
        out[i]=dict(n=len(a),wins=wins(a),contact=count(a,contact),direct=count(a,direct),
                 case_wins=int(d['success']),case_distance=float(d['cube_base_xy_m']),
                 case_contact_ticks=int(d['grasp_and_tool_cube_ticks']),case_samples=int(d['samples']))
    assert [out[i]['wins'] for i in range(7)]==[0,3,5,9,9,5,9]
    return out
def resources():
    """Trapezoid rule for short adjacent intervals in the recorded local GPU data."""
    power=data('power')
    assert len(power)==5920
    wh={}
    secs={}
    for c in conditions:
        for m in conditions[c]:
            for t in TASKS:
                for k in runs(c,m,t):
                    if c!='minimax': continue
                    a=sorted(select(power,run=k),key=lambda q:int(q['sample']))
                    assert len(a)>1
                    wh[k]=secs[k]=0
                    for p,q in zip(a,a[1:]):
                        gap=float(q['elapsed_s'])-float(p['elapsed_s'])
                        if 0<gap<=30 and p['power_w'] and q['power_w']:
                            wh[k]+=(float(p['power_w'])+float(q['power_w']))*.5*gap/3600
                            secs[k]+=gap
    out=[]
    for group in ('kling','uninterrupted','minimax'):
        c='minimax' if group=='minimax' else 'kling'
        for m in conditions[c]:
            ids={t:[k for k in runs(c,m,t) if group!='uninterrupted' or not k.endswith('tool-7901')] for t in TASKS}
            def balanced(f):
                return mean(mean(f(k) for k in sub) for sub in ids.values())
            keys=sum(ids.values(),[])
            n=len(keys)
            coverage=100*sum(secs[k] for k in keys)/sum(float(search[k]['all_wall_s']) for k in keys) if c=='minimax' else None
            if coverage is not None:assert 99.7<coverage<100
            out.append(dict(series=group,condition=m,runs=n,
                            search_episodes=balanced(lambda k:sum(int(r['episodes']) for r in costs if r['run']==k and r['stage'] in ('development','trial','recheck'))),
                            search_min=balanced(lambda k:float(search[k]['search_wall_s'])/60),
                            end_to_end_min=balanced(lambda k:float(search[k]['all_wall_s'])/60),
                            board_Wh=balanced(lambda k:wh[k]) if c=='minimax' else None,coverage_pct=coverage))
    assert [round(q['board_Wh'],2) for q in out if q['board_Wh']] == [9.78,25.28,80.34,40.20,59.82]
    assert [round(q['end_to_end_min'],2) for q in out[:4]]==[30.37,105.66,29.89,33.56]
    return out
def geometry():
    native=0
    for r in dev+final+fresh:
        if '-tool-' in r['run']:
            status=float(r['cube_base_xy_m'])<.60
        else:
            width=float(r['hole_half_width_m'])
            assert abs(width-float(r['peg_half_width_m'])-.003)<1e-8
            status=(float(r['peg_depth_m']) >= float(r['peg_half_length_m'])-.015 and
                    float(r['peg_head_linf_m'])<=width)
        assert bool(int(r['success']))==status,(r['run'],r['scene'])
        native+=1
    assert native==4760
    # Image-space landmark coordinates come from the archived generation records.
    landmarks=data('landmarks')
    assert len(landmarks)==726
    out={}
    for k in sorted({q['run'] for q in landmarks}):
        f=sorted(select(landmarks,run=k),key=lambda q:int(q['index']))
        assert len(f)==121 and list(map(lambda q:int(q['index']),f))==list(range(121))
        u=[q for q in f if float(q['wood_fraction_over_base'])>=.5]
        out[k]=dict(changed=len(u),first_s=float(u[0]['pts_s']) if u else None,
                    max_edge_motion_px=max(abs(float(q[z])-float(f[0][z])) for z in ('left_y_px','right_px') for q in f),
                    initial_fraction=float(f[0]['wood_fraction_over_base']),frame73_fraction=float(f[73]['wood_fraction_over_base']),
                    final_fraction=float(f[-1]['wood_fraction_over_base']))
    v=out['kling-startup-tool-7901']
    assert v['changed']==76 and v['frame73_fraction']==.913462 and v['max_edge_motion_px']==2
    subset=[q for q in group('kling','startup','tool','fresh') if q['success']=='1' and not strict(q)]
    assert len(subset)==12 and count(subset,direct)==12
    assert count(subset,contact)==10 and sum(not gt0(q['tool_cube_ticks']) for q in subset)==2
    return dict(native_labels=native,landmarks=out,excluded_kling_successes=len(subset),with_held_tool=count(subset,contact))

def research_questions():
    """Confirm contact, timing and robustness comparisons in the main text."""
    result = {}
    for c in ("standard","startup"):
        first=[r for r in dev if r["run"] in runs("kling",c,"tool") and r["step"]=="1"]
        assert len(first)==30
        result[c]={"first_edit_contacts":count(first,contact),
                   "first_edit_successes":wins(first),
                   "first_edit_strict":count(first,strict)}
        first_success=[]
        for k in runs("kling",c,"tool"):
            first_success.append(min(int(r["step"]) for r in dev if r["run"]==k and r["success"]=="1"))
        result[c]["first_success_edits"]=first_success
    assert [list(x.values()) for x in result.values()]==[[22,0,0,[3,2,2]],[21,10,10,[5,1,1]]]
    later=[]
    for arm in ("edit","frame","joint"):
        for k in runs("minimax",arm,"tool"):
            first_clip=min(int(r["step"]) for r in edits if r["run"]==k and r["exposure"]=="paired")
            first_win=min((int(r["step"]) for r in dev if r["run"]==k and r["success"]=="1"),default=None)
            later.append({"run":k,"first_display":first_clip,"first_success":first_win})
    assert sum(r["first_success"] is not None and r["first_success"]<r["first_display"] for r in later)==5
    result["later_video"]=later
    return result

def build(target):
    from displays import render
    for folder in ("analysis", "figures", "tables"):
        (target / folder).mkdir(parents=True, exist_ok=True)
    report = {
        "physical_episodes": ledger(), "by_series": conditions_report(),
        "primary": primary(), "geometry": geometry(), "resources": resources(),
        "ancillary": costs_report(), "case5197": trace(),
        "questions": research_questions(),
    }
    report["transfer"], blocks, ids = extension()
    (target / "analysis/results.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n",
    )
    render(report, search, curves, edits, blocks, ids, target)
    outputs = sorted(f for f in target.rglob("*") if f.is_file())
    for output in outputs:
        path = output.relative_to(target)
        reference = BASE / path.name if path.parts[0] == "analysis" else LATEX / path
        if reference.read_text(encoding="utf-8-sig").strip() != output.read_text(encoding="utf-8").strip():
            raise ValueError(f"Mismatch in {path}")
    assert len(outputs) == 11
    print("Verified 42 searches, 252 edits, 6,972 in-series episodes and 600 follow-up episodes.")
    print("Reproduced both plots, 7 numerical tables, the scene order and the full results JSON.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, help="Keep results in a new directory.")
    args = cli.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        build(args.out)
    else:
        with TemporaryDirectory() as work:
            build(Path(work))
