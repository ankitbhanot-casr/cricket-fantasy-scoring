import io, json, re, zipfile, math
from collections import defaultdict
from urllib.parse import urlparse
import requests
import pandas as pd

DATA_URL='https://cricsheet.org/downloads/ipl_json.zip'
NON_BOWLER={'run out','retired hurt','retired out','obstructing the field'}

def match_id(url):
    u=urlparse(url.strip())
    if u.scheme!='https' or u.hostname not in {'www.cricinfo.com','cricinfo.com','www.espncricinfo.com','espncricinfo.com'}:
        raise ValueError('Enter a valid HTTPS ESPNcricinfo link')
    m=re.search(r'-(\d+)/full-scorecard/?$',u.path)
    if not m: raise ValueError('URL must end in a match ID and /full-scorecard')
    return m.group(1)

def download():
    r=requests.get(DATA_URL,timeout=120); r.raise_for_status()
    if not zipfile.is_zipfile(io.BytesIO(r.content)): raise ValueError('Cricsheet did not return a ZIP archive')
    return r.content

def load_match(data,mid):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name=mid+'.json'
        if name not in z.namelist(): raise ValueError('Match not available in Cricsheet IPL dataset: '+mid)
        with z.open(name) as f: return json.load(f)

def default_stats():
    return dict(runs=0,balls=0,fours=0,sixes=0,dismissed=False,kind='',legal=0,conceded=0,wickets=0,dots=0,maidens=0,special_dismissals=0,catches=0,stumpings=0,solo=0,shared=0)

def extract(match,mid):
    teams=match['info']['teams']; all_rows=[]; audit=[]; summaries=[]
    for idx,inn in enumerate(match['innings'],1):
        batting_team=inn['team']; bowling_team=next(t for t in teams if t!=batting_team)
        super_over=bool(inn.get('super_over',False))
        innings_number=sum(not x.get('super_over',False) for x in match['innings'][:idx]) if not super_over else idx
        s=defaultdict(default_stats); active={'Batting':set(),'Bowling':set(),'Fielding':set()}
        total=0; legal_total=0; over_details={}
        for over in inn.get('overs',[]):
            per_bowler=defaultdict(lambda:{'runs':0,'legal':0})
            for d in over.get('deliveries',[]):
                b=d['batter']; w=d['bowler']; rr=d['runs']; ex=d.get('extras',{}); br=rr['batter']; total+=rr['total']
                wide='wides' in ex; nb='noballs' in ex
                active['Batting'].add(b);active['Bowling'].add(w)
                s[b]['runs']+=br
                if not wide:s[b]['balls']+=1
                if br==4 and not d.get('non_boundary',False):s[b]['fours']+=1
                if br==6 and not d.get('non_boundary',False):s[b]['sixes']+=1
                bowler_runs=br+ex.get('wides',0)+ex.get('noballs',0)
                s[w]['conceded']+=bowler_runs;per_bowler[w]['runs']+=bowler_runs
                if not wide and not nb:
                    s[w]['legal']+=1;legal_total+=1;per_bowler[w]['legal']+=1
                if rr['total']==0:s[w]['dots']+=1
                for wicket in d.get('wickets',[]):
                    out=wicket['player_out'];kind=wicket['kind'];s[out]['dismissed']=True;s[out]['kind']=kind
                    if kind not in NON_BOWLER:s[w]['wickets']+=1
                    if kind in {'bowled', 'lbw', 'caught and bowled', 'hit wicket'}:
                        s[w]['special_dismissals'] += 1
                    fs=list(dict.fromkeys(f['name'] for f in wicket.get('fielders',[]) if f.get('name')))
                    if kind=='caught':
                        for f in fs:s[f]['catches']+=1;active['Fielding'].add(f)
                    elif kind=='stumped':
                        for f in fs:s[f]['stumpings']+=1;active['Fielding'].add(f)
                    elif kind=='run out':
                        for f in fs:s[f]['solo' if len(fs)==1 else 'shared']+=1;active['Fielding'].add(f)
                    elif kind=='caught and bowled':pass
                    elif kind not in {'bowled','lbw','hit wicket','retired hurt','retired out','obstructing the field','stumped','caught','run out'}:
                        audit.append(f'Unusual dismissal: {kind}, innings {idx}')
                    if kind in {'caught','stumped','run out'} and not fs:audit.append(f'Missing fielder attribution: {out}, innings {idx}')
            for bowler,x in per_bowler.items():
                if x['legal']==6 and x['runs']==0:s[bowler]['maidens']+=1
        summaries.append({'Innings':innings_number,'Super Over':super_over,'Batting Team':batting_team,'Bowling Team':bowling_team,'Runs':total,'Legal Balls':legal_total})
        for category,players in active.items():
            for player in sorted(players):
                row={'Match ID':mid,'Innings':innings_number,'Super Over':super_over,'Team':batting_team if category=='Batting' else bowling_team,'Player':player,'Category':category}
                row.update(s[player]);all_rows.append(row)
    return pd.DataFrame(all_rows),pd.DataFrame(summaries),audit

def tier(value, brackets, default=0):
    for threshold,pts in brackets:
        if value<=threshold:return pts
    return default

def score(df,roles):
    rows=[]; audit=[]
    for _,r in df.iterrows():
        row={k:r[k] for k in ['Match ID','Innings','Super Over','Team','Player','Category']}
        def add(name,value,pts):row[name+' Value']=value;row[name+' Points']=round(float(pts),2)
        cat=r['Category'];player=r['Player'];role=roles.get(player,'')
        if cat=='Batting':
            runs=int(r.runs);balls=int(r.balls);fours=int(r.fours);sixes=int(r.sixes);dismissed=bool(r.dismissed)
            add('Runs',runs,min(runs,100)+2*max(runs-100,0))
            add('Fours',fours,fours);add('Sixes',sixes,2*sixes)
            add('Coming to Bat',balls,15 if balls>0 and not(dismissed and runs==0) else 0)
            diff=runs-balls;add('Strike Difference',diff,2*diff if diff>0 else diff)
            sr=100*runs/balls if balls else None
            srbonus=0 if sr is None or balls<10 else tier(sr,[(80,-20),(100,-10),(120,10),(150,20),(200,30)],50)
            add('Strike Rate Bonus',round(sr,3) if sr is not None else 'N/A',srbonus)
            add('Six Count Bonus',sixes,30 if 3<=sixes<=5 else 50 if sixes>=6 else 0)
            add('Four Count Bonus',fours,25 if 4<=fours<=7 else 35 if 8<=fours<=10 else 50 if fours>=11 else 0)
            milestones=sum(p for n,p in [(20,5),(30,10),(50,20),(75,35),(100,60)] if runs>=n)
            add('Run Milestones',runs,milestones)
            duck=('Diamond' if balls==0 else 'Golden' if balls==1 else 'Duck') if dismissed and runs==0 else 'None'
            add('Duck',duck,{'Diamond':-80,'Golden':-40,'Duck':-20,'None':0}[duck])
            # Relative SR and 200+ inning tier are applied in the second pass.
            if role.strip().lower() in {'bowler','bowling'}:
                for key in list(row):
                    if key.endswith(' Points') and row[key]<0:row[key]=0
            elif not role:
                audit.append(f'Missing locked role for {player}; bowler negative batting exemption not assessed')
        elif cat=='Bowling':
            balls=int(r.legal);runs=int(r.conceded);w=int(r.wickets);dots=int(r.dots);maidens=int(r.maidens)
            add('Wickets',w,30*w)
            add('Special Dismissals',int(r.special_dismissals),20*int(r.special_dismissals))
            difference=1.75*balls-runs
            add('Economy Formula',round(difference,2),3*difference if difference>=0 else 1.5*difference)
            add('Dot Balls',dots,2.5*min(dots,10)+4*max(0,dots-10))
            add('Maidens',maidens,75*maidens)
            er=6*runs/balls if balls else None
            ebonus=0 if balls<12 else tier(er,[(2.5,45),(4,30),(6,20),(8,15),(10,10),(11,5),(12,0),(14,-5)],-15)
            add('Economy Bracket',round(er,3) if er is not None else 'N/A',ebonus)
            concededbonus=0 if balls<18 else tier(runs,[(9,25),(19,15),(29,10),(39,5)],0)
            add('Runs Conceded Bonus',runs,concededbonus)
            dotbonus=tier(dots,[(2,0),(5,10),(8,15),(10,25),(13,35),(16,50)],70)
            add('Dot Milestone',dots,dotbonus)
            oversbonus=0 if balls==0 else 5 if balls<=6 else 15 if balls<=12 else 30 if balls<=18 else 50 if balls<=24 else 0
            add('Overs Bonus',f'{balls//6}.{balls%6}',oversbonus)
            milestone=sum(p for n,p in [(3,40),(4,50),(5,70)] if w>=n)+50*max(0,w-5)
            add('Wicket Milestones',w,milestone)
            if balls>24:audit.append(f'{player}: bowling overs beyond four not defined')
        elif cat=='Fielding':
            catches=int(r.catches);stump=int(r.stumpings);solo=int(r.solo);shared=int(r.shared)
            add('Catches',catches,20*catches);add('Stumpings',stump,20*stump)
            add('Solo Run Outs',solo,20*solo);add('Shared Run Outs',shared,10*shared)
            contributions=catches+stump+solo+shared
            add('Fielding Milestones',contributions,(20 if contributions>=3 else 0)+(40 if contributions>=5 else 0))
        rows.append(row)
    out=pd.DataFrame(rows)
    # Match innings totals and team SR, plus opponent batting run rate.
    for (mid,inn,super_over),group in df.groupby(['Match ID','Innings','Super Over']):
        bat=group[group.Category=='Batting']; bowl=group[group.Category=='Bowling']
        total_runs=int(bat.runs.sum())
        # Team extras cannot be recovered from batting records: derive innings totals from deliveries separately.
        # Handled by passing innings summaries into finalize().
    return out,audit

def finalize(scored,raw,summaries,roles):
    audit=[]
    for i,row in scored.iterrows():
        mid=row['Match ID'];inn=row['Innings'];super_over=row['Super Over'];cat=row['Category']
        summ=summaries[(summaries.Innings==inn)&(summaries['Super Over']==super_over)]
        if summ.empty:continue
        summ=summ.iloc[0]; team_sr=100*summ.Runs/summ['Legal Balls'] if summ['Legal Balls'] else None
        team_rr=6*summ.Runs/summ['Legal Balls'] if summ['Legal Balls'] else None
        rawrow=raw[(raw['Player']==row.Player)&(raw.Innings==inn)&(raw['Super Over']==super_over)&(raw.Category==cat)]
        if rawrow.empty:continue
        rr=rawrow.iloc[0]
        if cat=='Batting':
            balls=int(rr.balls);sr=100*rr.runs/balls if balls else None
            pts=15 if balls>=5 and sr is not None and team_sr is not None and sr>team_sr else -15 if balls>=5 else 0
            scored.at[i,'Team Strike Rate Value']=f'{sr:.2f} vs {team_sr:.2f}' if sr is not None and team_sr is not None else 'N/A'
            scored.at[i,'Team Strike Rate Points']=pts
            if summaries.loc[~summaries['Super Over'],'Runs'].gt(200).any() and balls>=10 and sr is not None:
                normal=scored.at[i,'Strike Rate Bonus Points']
                special=tier(sr,[(80,-40),(100,-20),(120,10),(150,20),(200,30)],50)
                scored.at[i,'Strike Rate Bonus Points']=special
                scored.at[i, 'Strike Rate Bonus Value'] = round(sr, 2)
                scored.at[i, 'Strike Rate Bonus Type'] = "200+ innings"
            if roles.get(row.Player,'').lower() in {'bowler','bowling'}:
                for col in scored.columns:
                    if col.endswith(' Points') and pd.notna(scored.at[i,col]) and scored.at[i,col]<0:scored.at[i,col]=0
        elif cat=='Bowling':
            balls=int(rr.legal);er=6*rr.conceded/balls if balls else None
            pts=25 if balls>=12 and er is not None and er<team_rr else -10 if balls>=12 and er>team_rr else 0
            scored.at[i,'Team Economy Value']=f'{er:.2f} vs {team_rr:.2f}' if er is not None and team_rr is not None else 'N/A'
            scored.at[i,'Team Economy Points']=pts
        if super_over:audit.append(f'Super Over special rules are not yet implemented for {row.Player}; points excluded')
    # Never substitute regular-innings scoring for special Super Over rules.
    for i in scored.index[scored['Super Over']]:
        for c in scored.columns:
            if c.endswith(' Points'): scored.at[i,c]=0
    pointcols=[c for c in scored if c.endswith(' Points')]
    scored['Category Total']=scored[pointcols].fillna(0).sum(axis=1).round(2)
    return scored,audit

def leaderboard(scored):
    x=scored.copy();x['Discipline']=x['Category'].where(~x['Super Over'],'Super Over')
    board=x.pivot_table(index=['Match ID','Team','Player'],columns='Discipline',values='Category Total',aggfunc='sum',fill_value=0).reset_index()
    for c in ['Batting','Bowling','Fielding','Super Over']:
        if c not in board:board[c]=0.0
    board['Total']=board[['Batting','Bowling','Fielding','Super Over']].sum(axis=1)
    board=board.sort_values('Total',ascending=False).reset_index(drop=True)
    board.insert(0,'Rank',range(1,len(board)+1))
    return board

def workbook(scored, board, summaries, audit):
    import io
    import pandas as pd

    buffer = io.BytesIO()

    with pd.ExcelWriter(
        buffer,
        engine="openpyxl"
    ) as writer:

        # Always create a visible worksheet first.
        pd.DataFrame({
            "Information": [
                "Cricket Fantasy Scoring Engine",
                "Detailed fantasy scoring report"
            ]
        }).to_excel(
            writer,
            sheet_name="Report Info",
            index=False
        )

        # Detailed scoring
        scored.to_excel(
            writer,
            sheet_name="Detailed Scoring",
            index=False
        )

        # Player leaderboard
        board.to_excel(
            writer,
            sheet_name="Leaderboard",
            index=False
        )

        # Innings summary
        summaries.to_excel(
            writer,
            sheet_name="Innings Summary",
            index=False
        )

        # Audit notes
        pd.DataFrame({
            "Audit Notes": audit or ["No audit warnings"]
        }).to_excel(
            writer,
            sheet_name="Audit",
            index=False
        )

        # Manual adjustments
        pd.DataFrame(columns=[
            "Match ID",
            "Innings",
            "Player",
            "Adjustment Type",
            "Points"
        ]).to_excel(
            writer,
            sheet_name="Manual Adjustments",
            index=False
        )

        # Apply basic formatting.
        for sheet in writer.sheets.values():

            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions

            for column in sheet.columns:

                letter = column[0].column_letter

                values = [
                    len(str(cell.value))
                    for cell in column
                    if cell.value is not None
                ]

                width = min(
                    max(values, default=12) + 2,
                    40
                )

                sheet.column_dimensions[letter].width = width

    buffer.seek(0)

    return buffer.getvalue()
