"""Bounded RVV memory transactions and whole-register moves."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Transfer:
    operation: str
    mode: str
    width: int
    group: int = 1
    fractional = False

    @property
    def widths(self):
        return (self.width, self.width)

    @property
    def key(self):
        return f'rv_{self.operation}_{self.mode}_{self.group}r_{self.width}'

    @property
    def text(self):
        if self.mode == 'whole':
            count = 'one register' if self.group == 1 else f'{self.group} consecutive registers'
            return f'the complete {self.operation} of {count} in {self.width}-bit units regardless of vector length'
        kind = dict(unit='consecutive elements', stride='every other element',
                    ordered='distinct indexed addresses in order', unordered='distinct indexed addresses in any order',
                    mask='the packed mask bytes', first='valid addresses in fault-only-first mode with unchanged vl')
        check = 'both neighboring guards' if self.operation=='store' else 'undisturbed inactive bytes'
        return f'the {self.width}-bit {self.operation} for {kind[self.mode]} and {check}'

    def statement(self, op):
        if self.operation == 'move':
            return op+' v16, v8'
        target = 'v16' if self.operation=='load' else 'v8'
        extra = dict(stride=', x30', ordered=', v5', unordered=', v5').get(self.mode,'')
        return f'{op} {target}, [x31]{extra}'

    def output_size(self, size):
        if self.operation == 'store':
            return (self.group if self.mode=='whole' else 2)*size + 16
        return self.group*size + (8 if self.mode=='first' else 0)

    def guest(self, size, setup):
        # 512 bytes of scratch. The memory area starts one guard past sp.
        # Build full-register inputs before setting the requested active length.
        w = self.width
        span = size*(self.group if self.mode=='whole' else 2)
        load = ['addi t6,sp,8', 'sd t3,0(sp)', f'sd a3,{8+span}(sp)',
                'vsetvli t2,zero,e8,m1,tu,mu']
        for i in range(self.group):
            load += [f'vxor.vi v{8+i},v2,{i}', f'vxor.vi v{16+i},v1,{i}']
        if self.operation != 'move':
            for i in range(span//size):
                load += [f'vxor.vi v6,v3,{8+i}', f'addi t1,t6,{i*size}', 'vs1r.v v6,(t1)']
        if self.mode == 'stride':
            load.append(f'li t5,{2*w//8}')
        if self.mode in ('ordered','unordered'):
            # XOR permutes power-of-two lane indices without repeated stores.
            load += [f'vsetvli t2,zero,e{w},m1,tu,mu', 'vid.v v5', 'ld t4,0(t0)',
                     f'andi t4,t4,{size*8//w-1}', 'vxor.vx v5,v5,t4',
                     f'vsll.vi v5,v5,{(w//8).bit_length()-1}']
        load.append(setup)
        save = []
        if self.operation != 'store':
            if self.mode == 'mask':
                # VLM uses ceil(vl/8) bytes and leaves its own tail unspecified.
                save = ['addi t4,t3,7','srli t4,t4,3','vsetvli t2,t4,e8,m1,tu,mu',
                        'vmv.v.v v1,v16','vs1r.v v1,(sp)']
            else:
                for i in range(self.group):
                    save += [f'addi t1,sp,{i*size}', f'vs1r.v v{16+i},(t1)']
                if self.mode == 'first':
                    save += ['csrr t4,vl', f'sd t4,{size}(sp)']
        return load, save

    def matches(self, size, vl, mask, a, b, c, observed):
        def registers(seed, start, count):
            block = seed.to_bytes(size,'little')
            return bytearray(v ^ k for k in range(start,start+count) for v in block)
        src = registers(b,0,self.group)
        dst = registers(a,0,self.group)
        mem = registers(c,8,self.group if self.mode=='whole' else 2)
        if self.mode == 'whole':
            if self.operation == 'move':
                return src == observed
            if self.operation == 'load':
                return mem == observed
            mem[:] = src
        else:
            width = self.width//8
            count = (vl+7)//8 if self.mode=='mask' else vl
            for i in range(count):
                index = i
                if self.mode == 'stride':
                    index *= 2
                if self.mode in ('ordered','unordered'):
                    index ^= mask % (size//width)
                lane = slice(i*width,(i+1)*width)
                address = slice(index*width,(index+1)*width)
                if self.operation == 'load':
                    dst[lane] = mem[address]
                else:
                    mem[address] = src[lane]
        if self.operation == 'store':
            return vl.to_bytes(8,'little') + mem + c.to_bytes(size,'little')[:8] == observed
        if self.mode == 'first':
            dst.extend(vl.to_bytes(8,'little'))
        return dst == observed


def transfers():
    for letter, action in [('l','load'),('s','store')]:
        yield f'v{letter}m.v', Transfer(action,'mask',8)
        for width in (8,16,32,64):
            for prefix, mode in [('', 'unit'), ('s','stride'), ('uxe','unordered'), ('oxe','ordered')]:
                suffix = prefix+'i' if prefix.endswith('e') else prefix+'e'
                yield f'v{letter}{suffix}{width}.v', Transfer(action,mode,width)
        for n in (1,2,4,8):
            if action == 'store':
                yield f'vs{n}r.v', Transfer(action,'whole',8,n)
            else:
                for width in (8,16,32,64):
                    yield f'vl{n}re{width}.v', Transfer(action,'whole',width,n)
    for width in (8,16,32,64):
        yield f'vle{width}ff.v', Transfer('load','first',width)
    for n in (2,4,8):
        yield f'vmv{n}r.v', Transfer('move','whole',8,n)
