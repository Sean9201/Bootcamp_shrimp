"""행동 요약(체류·이동 히트맵, 속도 분포, 누적 경로, 급이 영역 체류). 친구 작업 SHRIMP AI V2.1 을 옮김.

메모리는 격자 크기로 고정되고 추론 모델에 의존하지 않는다. 단위는 화면 픽셀.
"""
import base64, csv, math
import cv2
import numpy as np

class Behavior:
    """분석 한 번의 누적 행동 지표. roi 는 0–1 정규화 [x1, y1, x2, y2]."""

    def __init__(self,w,h,dt,roi=None,grid=32):
        self.w,self.h,self.dt,self.roi,self.grid=w,h,dt,roi,grid
        self.occ=np.zeros((grid,grid),np.float64)
        self.motion=np.zeros_like(self.occ)
        self.edges=np.array([0,10,25,50,75,100,150,250,500],dtype=float)
        self.hist=np.zeros(len(self.edges),np.int64)
        self.traj=np.zeros((round(480*h/max(w,h)),round(480*w/max(w,h)),3),np.uint8)
        self.inside_streak={}; self.roi_seconds=0.; self.closed_sum=0.; self.closed_n=0
        self.total_distance=0.; self.n=0
    def inside(self,x,y):
        if self.roi is None: return False
        a,b,c,d=self.roi; return a<=x/self.w<=c and b<=y/self.h<=d
    def cell(self,x,y):
        return min(self.grid-1,max(0,int(y/self.h*self.grid))),min(self.grid-1,max(0,int(x/self.w*self.grid)))
    def point(self,x,y):
        return round(x/self.w*(self.traj.shape[1]-1)),round(y/self.h*(self.traj.shape[0]-1))
    def update(self,current,previous,weight):
        roi_speeds=[]; inside={}
        for tid,(x,y) in current.items():
            self.occ[self.cell(x,y)]+=weight
            in_roi=self.inside(x,y)
            if in_roi: inside[tid]=self.inside_streak.get(tid,0.)+weight
            if tid in previous:
                px,py=previous[tid]; d=math.hypot(x-px,y-py); speed=d/self.dt
                self.motion[self.cell((x+px)/2,(y+py)/2)]+=d
                self.total_distance+=d; self.n+=1
                b=int(np.searchsorted(self.edges,speed,side='right')-1); self.hist[max(0,min(len(self.hist)-1,b))]+=1
                cv2.line(self.traj,self.point(px,py),self.point(x,y),(108,225,248),1,cv2.LINE_AA)
                if in_roi and self.inside(px,py): roi_speeds.append(speed)
        if self.roi is None:
            return dict(roi_count=None,roi_mean_speed=None,roi_observed_shrimp_seconds=None,roi_mean_tracklet_seconds=None,roi_completed_tracklets=None)
        for tid,dur in self.inside_streak.items():
            if tid not in inside: self.closed_sum+=dur; self.closed_n+=1
        self.inside_streak=inside; self.roi_seconds+=len(inside)*weight
        return dict(roi_count=len(inside),roi_mean_speed=float(np.mean(roi_speeds)) if roi_speeds else None,roi_observed_shrimp_seconds=self.roi_seconds,roi_mean_tracklet_seconds=self.closed_sum/self.closed_n if self.closed_n else None,roi_completed_tracklets=self.closed_n)
    def snapshot(self):
        ok,data=cv2.imencode('.png',self.traj)
        return {'grid':self.grid,'occupancy':self.occ.ravel().round(4).tolist(),'movement':self.motion.ravel().round(3).tolist(),'speed_edges':self.edges.tolist(),'speed_counts':self.hist.tolist(),'trajectory':base64.b64encode(data).decode('ascii') if ok else None,'distance_px':self.total_distance,'motion_samples':self.n,'roi_active_tracklets':len(self.inside_streak)}
    def save(self,out,first):
        with (out/'behavior_grids.csv').open('w',newline='',encoding='utf-8-sig') as f:
            w=csv.writer(f); w.writerow(['grid_row','grid_col','occupancy_shrimp_seconds','movement_px'])
            for y in range(self.grid):
                for x in range(self.grid): w.writerow([y,x,self.occ[y,x],self.motion[y,x]])
        with (out/'speed_histogram.csv').open('w',newline='',encoding='utf-8-sig') as f:
            w=csv.writer(f); w.writerow(['lower_inclusive_px_s','upper_exclusive_px_s','count'])
            for i,n in enumerate(self.hist): w.writerow([self.edges[i],self.edges[i+1] if i+1<len(self.edges) else '',int(n)])
        h,w=self.traj.shape[:2]; bg=cv2.resize(first,(w,h),interpolation=cv2.INTER_AREA)
        for arr,name in ((self.occ,'occupancy'),(self.motion,'movement')):
            v=np.clip(arr/max(float(arr.max()),1e-12)*255,0,255).astype(np.uint8)
            v=cv2.resize(v,(w,h),interpolation=cv2.INTER_NEAREST)
            color=cv2.applyColorMap(v,cv2.COLORMAP_INFERNO); img=cv2.addWeighted(bg,.35,color,.65,0)
            img[v==0]=bg[v==0]//2
            self.write(out/(name+'.png'),img)
        img=(bg*.42).astype(np.uint8); m=np.any(self.traj>0,axis=2); img[m]=self.traj[m]; self.write(out/'trajectories.png',img)
    @staticmethod
    def write(path,img):
        ok,data=cv2.imencode('.png',img)
        if not ok: raise RuntimeError('Cannot save behavior map')
        data.tofile(str(path))
