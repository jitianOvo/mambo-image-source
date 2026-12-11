"""Shared, unit-consistent labels for both download pages."""
import time


def size(value):
    return f'{max(0,value)/1048576:.1f} MiB'


def download_text(event):
    total=max(0,event.get('total',0));completed=min(total,max(0,event.get('completed',0)))
    percent=100*completed/total if total else 0
    speed=max(0,event.get('speed',0))
    eta=event.get('eta')
    remaining='计算中' if eta is None else f'{int(max(0,eta))//60}:{int(max(0,eta))%60:02d}'
    return (f'{percent:.0f}%   ·   {size(completed)} / {size(total)}   ·   '
            f'{size(speed)}/s   ·   剩余 {remaining}   ·   {event.get("engine","内置引擎")}')


class TransferMeter:
    def __init__(self):self.reset()
    def reset(self):self.last=time.monotonic();self.bytes=0;self.speed=0
    def text(self,received):
        now=time.monotonic();elapsed=now-self.last
        if elapsed>=.2:
            self.speed=max(0,received-self.bytes)/elapsed
            self.last,self.bytes=now,received
        return f'已接收 {size(received)}   ·   {size(self.speed)}/s'
