import {reference} from './feedingMath.js';
export function estimateIntake(count, week){
 const n=String(count??'').trim()===''?NaN:Number(count), j=Number(week);
 if(!Number.isInteger(n)||n<1||n>1e8||!Number.isInteger(j)||j<1||j>=reference.length)return null;
 const before=reference[j-1],after=reference[j],gain=after.weight-before.weight,fe=after.fe;
 const perWeek=gain/(fe/100),perDay=perWeek/7;
 return {n,week:j,from:before.weight,to:after.weight,gain,fe,perDay,perWeek,daily:n*perDay,weekly:n*perWeek};
}
export function intakeCSV(result,source){
 const rows=[['항목','값'],['마릿수',result.n],['마릿수 출처',source],['참고 주차',result.week],['초기 평균 체중(g)',result.from],['종료 평균 체중(g)',result.to],['개체당 평균 증체량(g)',result.gain],['사료효율(%)',result.fe],['개체당 일평균 사료 환산량(g)',result.perDay],['집단 일평균 사료 환산량(g)',result.daily],['집단 7일 사료 환산량(g)',result.weekly],['전제','사료효율 분모가 실제 섭취량이고 집단 사료효율을 개체 평균 증체량에 적용 가능하다고 가정'],['한계','실측 또는 검증된 예측이 아니며 폐사·환경·사료 차이 미반영. 분모가 공급량이면 공급량 환산값'],['출처','인공지능 부트캠프_양식(1).pptx 17장']];
 return '\uFEFF'+rows.map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n');
}
