"""반자동 클릭 라벨링 도구: 지금 모델이 후보를 미리 찍고(propose), 사람은 웹 화면에서 확인만 한다(serve).

결과는 docs/interfaces.md 의 clicks.csv · distractors.csv 형식으로 저장해 그대로 재학습·평가에 쓴다.
실행: python -m shrimp_ai.labeler propose <wav> --out <작업폴더>  →  python -m shrimp_ai.labeler serve <작업폴더>
"""
