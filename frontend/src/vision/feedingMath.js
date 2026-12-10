export const reference = [
 {label:'초기', weight:5.90, total:177.1, fe:null, sgr:null},
 {label:'1주차',weight:6.85,total:205.4,fe:54.31,sgr:2.12},
 {label:'2주차',weight:8.36,total:250.8,fe:32.82,sgr:2.85},
 {label:'3주차',weight:9.98,total:289.5,fe:27.98,sgr:2.53},
 {label:'4주차',weight:11.56,total:323.8,fe:23.69,sgr:2.10}
];
const read = x => String(x??'').trim()==='' ? NaN : Number(x);
export function calculate({count,weight,rate,frequency}) {
 const n=read(count),w=read(weight),r=read(rate),k=read(frequency);
 if(!Number.isInteger(n)||n<1||n>1e8||!Number.isFinite(w)||w<=0||w>1000||!Number.isFinite(r)||r<0||r>100||!Number.isInteger(k)||k<1||k>100)return null;
 const biomass=n*w,daily=biomass*r/100;
 return {n,w,r,k,biomass,daily,meal:daily/k,weekly:daily*7};
}
export function comparison(result){if(!result)return [];return [...new Set([Math.max(1,Math.round(result.n/2)),result.n,result.n*2])].map(n=>({n,biomass:n*result.w,daily:n*result.w*result.r/100,meal:n*result.w*result.r/100/result.k}));}
export function csv(result,source,countSource){const a=[['항목','값'],['마릿수',result.n],['마릿수 출처',countSource],['평균 체중(g)',result.w],['체중 출처',source],['사용자 설정 급이율(%)',result.r],['일일 급이 횟수',result.k],['총생물량(g)',result.biomass],['일일 기준 공급량(g)',result.daily],['1회 균등 공급량(g)',result.meal],['7일 고정 조건 공급량(g)',result.weekly],['주의','산술 시나리오이며 검증된 최적 급이량이 아님']];return '\uFEFF'+a.map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n');}
