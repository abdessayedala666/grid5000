#!/usr/bin/env python3
"""Configure TeaStore's browse JMeter plan for our run:
   - point it at the in-cluster WebUI service (teastore-webui:8080)
   - make user count / ramp / duration overridable via -J properties
   - enable the scheduler so the load phase stops after `duration` seconds
Usage: configure_jmx.py IN.jmx OUT.jmx
"""
import re
import sys

src, dst = sys.argv[1], sys.argv[2]
t = open(src, encoding="utf-8").read()


def setarg(t, name, val):
    pat = re.compile(
        r'(<stringProp name="Argument\.name">' + re.escape(name)
        + r'</stringProp>\s*<stringProp name="Argument\.value">)(.*?)(</stringProp>)',
        re.S)
    return pat.sub(lambda m: m.group(1) + val + m.group(3), t, count=1)


t = setarg(t, "hostname", "teastore-webui")
t = setarg(t, "port", "8080")
t = setarg(t, "num_user", "${__P(num_user,100)}")
t = setarg(t, "ramp_up", "${__P(ramp_up,60)}")
t = t.replace('<boolProp name="ThreadGroup.scheduler">false</boolProp>',
              '<boolProp name="ThreadGroup.scheduler">true</boolProp>')
t = t.replace('<stringProp name="ThreadGroup.duration"></stringProp>',
              '<stringProp name="ThreadGroup.duration">${__P(duration,900)}</stringProp>')

open(dst, "w", encoding="utf-8").write(t)
print("wrote", dst)
