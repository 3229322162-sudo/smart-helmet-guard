from array import array


class CircularBuffer:
    def __init__(self, max_size):
        if type(max_size) is not int or not 1 <= max_size <= 512:
            raise ValueError('invalid capacity')
        self.data = array('I', [0]*max_size)
        self.max_size = max_size
        self.clear()

    def __len__(self):
        return self.count

    def is_empty(self):
        return self.count == 0

    def append(self, item):
        self.data[(self.head+self.count) % self.max_size] = item
        if self.count == self.max_size:
            self.head = (self.head+1) % self.max_size
        else:
            self.count += 1

    def pop(self):
        if not self.count:
            raise IndexError('empty buffer')
        value = self.data[self.head]
        self.head = (self.head+1) % self.max_size
        self.count -= 1
        return value

    def pop_head(self):
        if not self.count:
            raise IndexError('empty buffer')
        self.count -= 1
        return self.data[(self.head+self.count) % self.max_size]

    def clear(self):
        self.head = self.count = 0
