"""Deterministic, side-effect-free hardware doubles for desktop regression tests."""
import sys
import types
import struct
import gc
sys.dont_write_bytecode = True
PERIOD = 1 << 30


class Clock(types.ModuleType):
    def __init__(self):
        super().__init__('utime')
        self.ms = 100000
        self.abort_at = None

    def ticks_ms(self):
        return self.ms % PERIOD

    def ticks_us(self):
        return (self.ms * 1000) % PERIOD

    def ticks_diff(self,a,b):
        return (a-b+PERIOD//2) % PERIOD - PERIOD//2

    def ticks_add(self,a,b):
        return (a+b) % PERIOD

    def sleep_ms(self,ms):
        self.ms += ms
        if self.abort_at is not None and self.ms >= self.abort_at:
            raise KeyboardInterrupt()

    def sleep_us(self,us):
        pass

    def sleep(self,seconds):
        self.sleep_ms(int(seconds*1000))

    def time(self):
        return 1800000000 + self.ms//1000


clock = Clock()
# Patch monotonic helpers on the stdlib module as firmware modules import `time`.
import time
for key in ('ticks_ms','ticks_us','ticks_diff','ticks_add','sleep_ms','sleep_us'):
    setattr(time,key,getattr(clock,key))
sys.modules['utime'] = clock
sys.modules['ustruct'] = struct
if not hasattr(gc,'mem_free'):
    gc.mem_free = lambda: 18000


class Pin:
    IN=0; OUT=1; PULL_UP=2; PULL_DOWN=3; IRQ_RISING=1; IRQ_FALLING=2
    pins = {}

    def __new__(cls,name,*a,**kw):
        name = name if name.startswith('P') else 'P'+name
        if name not in cls.pins:
            pin=super().__new__(cls);pin.name=name;pin.level=0;pin.handler=None
            cls.pins[name]=pin
        return cls.pins[name]

    def __init__(self,name,*a,**kw):
        if 'value' in kw:
            self.level=kw['value']

    def value(self,value=None):
        if value is not None:
            self.level=value
        return self.level

    def irq(self,handler=None,**kw):
        self.handler=handler


class ADC:
    def __init__(self,pin):
        self.raw=47000
    def read_u16(self):
        return self.raw


class I2C:
    def __init__(self,*a,**kw):
        self.reg={0xFF:0x15,0x0F:0x33}
        self.pointer=0
        self.writes=[]
        self.fifo=[]
        self.stuck_reset=False
    def scan(self):return [0x18,0x38,0x57]
    def writeto_mem(self,address,reg,data):
        self.writes.append((address,reg,bytes(data)))
        self.reg[reg]=data[0]
        if reg==0x09 and data[0] & 0x40 and not self.stuck_reset:self.reg[reg]=0
    def readfrom_mem(self,address,reg,size):
        if address==0x18 and reg==0x0F:return b'\x33'
        if reg==(0x28|0x80):return b'\x00\x00\x00\x00\x00\x05'
        if reg==0x07:
            if self.fifo:
                self.reg[0x06]=(self.reg.get(0x06,0)+1)&31
                red,ir=self.fifo.pop(0)
                return red.to_bytes(3,'big')+ir.to_bytes(3,'big')
            return bytes(size)
        return bytes((self.reg.get(reg,0),))*size
    def readfrom_mem_into(self,address,reg,buffer):buffer[:]=self.readfrom_mem(address,reg,len(buffer))
    def writeto(self,address,data):
        self.pointer=data[0]
        if len(data)>1:self.writeto_mem(address,data[0],data[1:])
    def readfrom(self,address,size):return self.readfrom_mem(address,self.pointer,size)
    def deinit(self):pass


class UART:
    def __init__(self,*a,**kw):self.data=bytearray();self.closed=False
    def any(self):return len(self.data)
    def read(self,n):
        out=bytes(self.data[:n]);del self.data[:n];return out
    def deinit(self):self.closed=True


machine=types.ModuleType('machine')
machine.Pin=Pin;machine.ADC=ADC;machine.I2C=I2C;machine.SoftI2C=I2C;machine.UART=UART
machine.disable_irq=lambda:0;machine.enable_irq=lambda state:None
machine.bitstream=lambda *a:None
machine.WDT=lambda **kw:types.SimpleNamespace(feed=lambda:None)
sys.modules['machine']=machine


class SMS:
    sent=[];closed=0;success=True;hook=None
    def send(self,number,message):
        type(self).sent.append((number,message))
        if type(self).hook:type(self).hook()
        return type(self).success
    def deinit(self):type(self).closed+=1


class Voice:
    STATE_CONNECT=1;STATE_END=2;STATE_IDLE=0
    calls=[];closed=0;hung=0
    def init(self,callback):self.callback=callback;return True
    def dial(self,number):type(self).calls.append(number);return True
    def hangup(self):type(self).hung+=1
    def deinit(self):type(self).closed+=1


class Audio:
    TTS_END=1;TTS_STOP=2
    def init(self,callback):return False
    def deinit(self):pass
    def tts_stop(self):pass


quectel=types.ModuleType('quectel')
quectel.SMS=SMS;quectel.Voice=Voice;quectel.Audio=Audio
sys.modules['quectel']=quectel
