export function assessResources({freeMiB,totalMiB,appRssMiB,queuedWork,minimumMiB=4096}={}){
 const valid=Number.isFinite(freeMiB)&&freeMiB>=0&&Number.isFinite(totalMiB)&&totalMiB>0&&freeMiB<=totalMiB&&Number.isFinite(minimumMiB)&&minimumMiB>=0;
 const pressure=!valid?'unknown':freeMiB<minimumMiB?'high':'normal';
 const workload=Number.isSafeInteger(queuedWork)&&queuedWork>=0?queuedWork:null;
 return {pressure,freeMiB:valid?freeMiB:null,totalMiB:valid?totalMiB:null,appRssMiB:Number.isFinite(appRssMiB)&&appRssMiB>=0?appRssMiB:null,queuedWork:workload,allowHeavyBuild:valid&&freeMiB>=minimumMiB&&workload===0,allowWorkerShutdown:false,automaticAction:false,note:'Advisory only; never pause durable jobs. Heavy build still requires explicit approval and verified disk/dependencies.'};
}
