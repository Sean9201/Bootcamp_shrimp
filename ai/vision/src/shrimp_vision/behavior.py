"""원본 행동 집계. ROI 체류량·그리드·속도 분포의 수식과 순서를 보존한다."""
import csv, math
import cv2
import numpy as np

class Behavior:
    """연속 중심점과 관찰 간격으로 행동을 집계한다."""
    def __init__(self,w,h,dt,roi=None,grid=32):
        """원본 크기·관찰 간격·정규화 ROI로 고정 크기 집계를 만든다."""
        self.w,self.h,self.dt,self.roi,self.grid=w,h,dt,roi,grid
        self.occ=np.zeros((grid,grid),np.float64)
        self.motion=np.zeros_like(self.occ)
        self.edges=np.array([0,10,25,50,75,100,150,250,500],dtype=float)
        self.hist=np.zeros(len(self.edges),np.int64)
        self.traj=np.zeros((round(480*h/max(w,h)),round(480*w/max(w,h)),3),np.uint8)
        self.inside_streak={}; self.roi_seconds=0.; self.closed_sum=0.; self.closed_n=0
        self.total_distance=0.; self.n=0
    def inside(self,x,y):
        """ROI 경계를 포함하여 중심점의 관찰 여부를 판정한다."""
        if self.roi is None: return False
        a,b,c,d=self.roi; return a<=x/self.w<=c and b<=y/self.h<=d
    def cell(self,x,y):
        """경계 밖 중심점도 원본처럼 가장자리 셀에 제한한다."""
        return min(self.grid-1,max(0,int(y/self.h*self.grid))),min(self.grid-1,max(0,int(x/self.w*self.grid)))
    def point(self,x,y):
        """원본 좌표를 경로 표시 캔버스 좌표로 변환한다."""
        return round(x/self.w*(self.traj.shape[1]-1)),round(y/self.h*(self.traj.shape[0]-1))
    def update(self,current,previous,weight):
        """연속 ID 변위와 관찰 시간으로 그리드·체류량을 갱신한다."""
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
        """원본 반올림 자리수와 PNG 경로 이미지를 반환한다."""
        ok,data=cv2.imencode('.png',self.traj)
        import base64
        return {'grid':self.grid,'occupancy':self.occ.ravel().round(4).tolist(),'movement':self.motion.ravel().round(3).tolist(),'speed_edges':self.edges.tolist(),'speed_counts':self.hist.tolist(),'trajectory':base64.b64encode(data).decode('ascii') if ok else None,'distance_px':self.total_distance,'motion_samples':self.n,'roi_active_tracklets':len(self.inside_streak)}
    def save(self,out,first):
        """원본 CSV BOM·열 순서와 히트맵·경로 PNG를 저장한다."""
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
        """한글 경로를 지원하는 원본 PNG 저장 방식을 유지한다."""
        ok,data=cv2.imencode('.png',img)
        if not ok: raise RuntimeError('Cannot save behavior map')
        data.tofile(str(path))
