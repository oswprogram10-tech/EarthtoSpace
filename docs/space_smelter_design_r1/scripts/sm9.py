import sys,pickle; sys.path.insert(0,'/tmp/claude-0/s/447853374976/scratchpad/expD')
from game.core.engine import SimulationCore
st=pickle.load(open('/tmp/claude-0/s/447853374976/scratchpad/luna.pkl','rb'))
c=SimulationCore(st); c.step_week(); print('done',st.current_week)
