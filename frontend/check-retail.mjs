import fs from 'node:fs';
import {readTransactions,calculate} from './src/features/analytics/calculations.ts';
const source=fs.readFileSync('./src/features/data/pages/DataPage.tsx','utf8');
const fn=source.slice(source.indexOf('function parseCsv'),source.indexOf('export default function'));
const {stripTypeScriptTypes}=await import('node:module');
const parseCsv=new Function(stripTypeScriptTypes(fn)+';return parseCsv')();
const records=parseCsv(fs.readFileSync('C:/Users/ACER/Downloads/Online%20Retail.csv','utf8').replace(/^\uFEFF/,''));
const parsed=readTransactions({columns:records[0],rows:records.slice(1)});
const rows=parsed.rows;
const summarize=r=>({kpis:r.values.slice(0,6),rows:r.rows.length,eligible:r.eligible,missing:r.missing,cancellationRatio:r.cancellationRatio,missingRate:r.missingRate,adjustment:r.adjustment,zeroPrice:r.zeroPrice,negativePrice:r.negativePrice});
console.log(JSON.stringify({total:records.length-1,valid:rows.length,invalid:parsed.invalid,columns:records[0]},null,2));
for(const [id,s,e,ps,pe,c,p] of [
 ['T1','2010-12-01','2011-12-09','','','',''],
 ['T2','2011-11-01','2011-11-30','2011-10-01','2011-10-31','',''],
 ['T3','2011-04-01','2011-04-30','2011-03-01','2011-03-31','Singapore',''],
 ['T4','2011-11-01','2011-11-30','2011-10-01','2011-10-31','','85123A'],
 ['T5','2011-05-01','2011-05-31','2011-04-01','2011-04-30','Netherlands','']
]) {
 const a=calculate(rows,s,e,c,p),b=ps?calculate(rows,ps,pe,c,p):null;
 const denominator=calculate(rows,s,e,id==='T5'?'':c,id==='T4'?'':p).values[0];
 console.log(JSON.stringify({id,current:summarize(a),previous:b?summarize(b):null,change:b?a.values.slice(0,6).map((v,i)=>({absolute:v-b.values[i],percent:b.values[i]?(v-b.values[i])/b.values[i]*100:null})):null,contribution:denominator?a.values[0]/denominator*100:null},null,2));
}
