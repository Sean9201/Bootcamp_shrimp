"""새우·사료·미세 입자 마스크(YOLO 상자 + OpenCV 국소 대비). 친구 작업 SHRIMP AI V2.1 의 masks_fast 를 옮김.

SAM 같은 정답 분할이 아니라 상자 주변 밝기 대비로 고른 근사 마스크다. 사료 면적은 픽셀 면적이며 무게가 아니다.
"""
import cv2
import numpy as np

SHRIMP='#35E38A'; FEED='#35D9F4'; DOT='#F1A15C'


def ring_threshold(contrast, box, pad, minimum, factor):
    """상자 바깥 고리 영역의 중앙값 + factor·MAD 를 임계값으로(최소 minimum)."""
    x1,y1,x2,y2=box
    h,w=contrast.shape
    ax,bx=max(0,x1-pad),min(w,x2+pad)
    ay,by=max(0,y1-pad),min(h,y2+pad)
    patch=contrast[ay:by,ax:bx]
    ring=np.ones(patch.shape,dtype=bool)
    ring[y1-ay:y2-ay,x1-ax:x2-ax]=False
    vals=patch[ring]
    if not vals.size: return minimum
    center=float(np.median(vals))
    noise=1.4826*float(np.median(np.abs(vals-center)))
    return max(minimum,center+factor*noise)


def make_masks(frame, boxes, names, shrimp_min_contrast=1.8, add_dots=True):
    """프레임 + 상자·클래스 이름 → (새우, 사료, 미세 입자) 불리언 마스크와 미세 입자 개수."""
    h,w=frame.shape[:2]
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY).astype(np.float32)
    dark=cv2.GaussianBlur(gray,(0,0),4.0)-gray
    shrimp_dark=cv2.GaussianBlur(gray,(0,0),12.0)-gray
    shrimp_mask=np.zeros((h,w),bool); feed_mask=np.zeros((h,w),bool); dot_mask=np.zeros((h,w),bool)
    allowed=np.ones((h,w),bool) if add_dots else None
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(3,3))
    a=np.asarray(boxes).reshape(-1,4)
    coords=np.concatenate((np.floor(a[:,:2]),np.ceil(a[:,2:])),axis=1).astype(int)
    coords=np.clip(coords,0,np.array([w,h,w,h]))
    for box,name in zip(coords.tolist(),names):
        x1,y1,x2,y2=box
        if x2<=x1 or y2<=y1: continue
        if add_dots: allowed[y1:y2,x1:x2]=False
        if name=='feed':
            threshold=ring_threshold(dark,box,8,1.,1.5)
            feed_mask[y1:y2,x1:x2]|=dark[y1:y2,x1:x2]>threshold
        elif name=='shrimp':
            threshold=ring_threshold(shrimp_dark,box,12,shrimp_min_contrast,1.5)
            roi=shrimp_dark[y1:y2,x1:x2]
            weak=cv2.morphologyEx((roi>threshold).astype(np.uint8),cv2.MORPH_CLOSE,kernel)
            strong=roi>max(3.5,threshold*1.7)
            n,labels,stats,_=cv2.connectedComponentsWithStats(weak,connectivity=8)
            keep=np.zeros(n,dtype=bool)
            keep[labels[strong]]=True
            keep &= stats[:,cv2.CC_STAT_AREA]>=5
            keep[0]=False
            shrimp_mask[y1:y2,x1:x2]|=keep[labels]
    dot_count=0
    if add_dots:
        binary=(dark>30).astype(np.uint8)
        n,labels,stats,_=cv2.connectedComponentsWithStats(binary,connectivity=8)
        valid=(stats[:,cv2.CC_STAT_AREA]>=1)&(stats[:,cv2.CC_STAT_AREA]<=40)
        valid[0]=False
        # Background label 0 is already invalid. Only foreground positions matter.
        pos=np.flatnonzero(binary)
        foreground_labels=labels.ravel()[pos]
        valid[foreground_labels[~allowed.ravel()[pos]]]=False
        dot_count=int(np.count_nonzero(valid))
        dot_mask.ravel()[pos]=valid[foreground_labels]
    return shrimp_mask,feed_mask,dot_mask,dot_count


def render(frame, shrimp_mask, feed_mask, dot_mask):
    """마스크를 색으로 덧칠한 화면용 프레임."""
    out=frame.copy()
    src=frame.reshape(-1,3); dst=out.reshape(-1,3)
    for mask,color,alpha in ((shrimp_mask & ~feed_mask,SHRIMP,.65),(feed_mask,FEED,.75),(dot_mask,DOT,.75)):
        pos=np.flatnonzero(mask)
        bgr=np.array([int(color[i:i+2],16) for i in (5,3,1)],dtype=np.float32)
        dst[pos]=(src[pos]*(1-alpha)+bgr*alpha).astype(np.uint8)
    return out
