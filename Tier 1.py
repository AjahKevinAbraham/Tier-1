import time
import threading
import tkinter as tk
from tkinter import messagebox

# =============================================================================
# CONSTANTS
# =============================================================================

STATE_AT_HOME = 101
STATE_AT_IMAGING = 120
STATE_AT_SLOT = 140

BLOCK_SIZE = 60
AREA_WIDTH = 400
AREA_HEIGHT = 300
PALLET_X = 160.0
PALLET_Y = 410.0

# =============================================================================
# MOCK ADS (SIMULATOR MODE - NO REAL MACHINE NEEDED)
# =============================================================================

class ADSClient:
    def __init__(self, *args, **kwargs):
        self.state = STATE_AT_HOME

    def open(self, **kwargs):
        pass

    def close(self):
        pass

    def read_symbol(self, symbol):
        return self.state

    def write_symbol(self, symbol, value):
        name = str(symbol)

        if "send_pallet" in name:
            time.sleep(1)
            self.state = STATE_AT_IMAGING

        elif "release_from_imaging" in name:
            time.sleep(1)
            self.state = STATE_AT_SLOT

        elif "return_pallet" in name:
            time.sleep(1)
            self.state = STATE_AT_HOME

        elif "transfer_item" in name:
            time.sleep(1)

class ADSSymbol:
    def __init__(self, name, typ):
        self.name = name

    def __str__(self):
        return self.name

INT = BOOL = LREAL = None

LOCAL_NET_ID = None
PLC_IP = None
PLC_NET_ID = None
PLC_PORT = None

# =============================================================================
# STORAGE SLOT
# =============================================================================

class StorageSlot:
    def __init__(self, column, row, x, y):
        self.column = column
        self.row = row
        self.x = x
        self.y = y
        self.product = None

    def is_empty(self):
        return self.product is None

    def label(self):
        return f"C{self.column}R{self.row}"

# =============================================================================
# STORAGE GRID
# =============================================================================

class StorageGrid:
    def __init__(self):
        self.slots = []
        half = BLOCK_SIZE / 2

        columns = AREA_WIDTH // BLOCK_SIZE
        rows = AREA_HEIGHT // BLOCK_SIZE

        for col in range(columns):
            for row in range(rows):
                x = half + col * BLOCK_SIZE
                y = half + row * BLOCK_SIZE
                self.slots.append(StorageSlot(col, row, x, y))

    def get_next_free_slot(self):
        for slot in self.slots:
            if slot.is_empty():
                return slot
        return None

    def find_slot_with_product(self, product_name):
        for slot in self.slots:
            if slot.product == product_name:
                return slot
        return None

# =============================================================================
# WAREHOUSE (STOCK TRACKING)
# =============================================================================

class Warehouse:
    def __init__(self):
        self.stock = {}
        self.event_log = []

    def add_item(self, product_name):
        self.stock[product_name] = self.stock.get(product_name, 0) + 1
        msg = f"IN: {product_name} → total {self.stock[product_name]}"
        self._log(msg)
        return msg

    def remove_item(self, product_name):
        if self.stock.get(product_name, 0) == 0:
            raise ValueError("No stock available")

        self.stock[product_name] -= 1
        msg = f"OUT: {product_name} → total {self.stock[product_name]}"
        self._log(msg)
        return msg

    def has_stock(self, product_name):
        return self.stock.get(product_name, 0) > 0

    def get_stock_summary(self):
        if not self.stock:
            return ["(empty)"]
        return [f"{k}: {v}" for k, v in self.stock.items()]

    def _log(self, msg):
        t = time.strftime("%H:%M:%S")
        self.event_log.append(f"[{t}] {msg}")

# =============================================================================
# MACHINE CONNECTION
# =============================================================================

class MachineConnection:
    def __init__(self):
        self.client = ADSClient()
        self.connected = False

        self.sym_conveyor_state = ADSSymbol("StatusVars.ConveyorState", INT)
        self.sym_lifter_state = ADSSymbol("StatusVars.LifterState", INT)

        self.sym_send_pallet = ADSSymbol("Remote.send_pallet", BOOL)
        self.sym_release_imaging = ADSSymbol("Remote.release_from_imaging", BOOL)
        self.sym_return_pallet = ADSSymbol("Remote.return_pallet", BOOL)
        self.sym_transfer_item = ADSSymbol("Remote.transfer_item", BOOL)

    def connect(self):
        self.client.open()
        self.connected = True

    def disconnect(self):
        self.client.close()
        self.connected = False

    def read_conveyor_state(self):
        return self.client.read_symbol(self.sym_conveyor_state)

    def read_lifter_state(self):
        return 0  # always ready in simulator

    def send_pallet(self):
        self.client.write_symbol(self.sym_send_pallet, True)

    def release_from_imaging(self):
        self.client.write_symbol(self.sym_release_imaging, True)

    def return_pallet(self):
        self.client.write_symbol(self.sym_return_pallet, True)

    def transfer_item(self, fx, fy, tx, ty):
        self.client.write_symbol(self.sym_transfer_item, True)

    def wait_for_state(self, state, timeout=10):
        start = time.time()
        while time.time() - start < timeout:
            if self.read_conveyor_state() == state:
                return True
            time.sleep(0.2)
        return False

# =============================================================================
# CONTROLLER
# =============================================================================

class WMSController:
    def __init__(self, on_update):
        self.machine = MachineConnection()
        self.warehouse = Warehouse()
        self.grid = StorageGrid()
        self.on_update = on_update
        self.busy = False

    def connect(self):
        self.machine.connect()
        self.on_update("Connected")

    def disconnect(self):
        self.machine.disconnect()

    def receive_block(self, name):
        threading.Thread(target=self._receive, args=(name,), daemon=True).start()

    def dispatch_block(self, name):
        threading.Thread(target=self._dispatch, args=(name,), daemon=True).start()

    def _receive(self, name):
        if self.busy:
            return
        self.busy = True

        try:
            slot = self.grid.get_next_free_slot()
            if not slot:
                self.on_update("ERROR: Storage full")
                return

            self.on_update("Waiting home")
            if not self.machine.wait_for_state(STATE_AT_HOME): return

            self.on_update("To imaging")
            self.machine.send_pallet()
            if not self.machine.wait_for_state(STATE_AT_IMAGING): return

            self.on_update("To slot")
            self.machine.release_from_imaging()
            if not self.machine.wait_for_state(STATE_AT_SLOT): return

            self.on_update(f"Storing in {slot.label()}")
            self.machine.transfer_item(PALLET_X, PALLET_Y, slot.x, slot.y)

            self.machine.return_pallet()
            self.machine.wait_for_state(STATE_AT_HOME)

            slot.product = name
            msg = self.warehouse.add_item(name)
            self.on_update(msg)

        finally:
            self.busy = False

    def _dispatch(self, name):
        if self.busy:
            return
        self.busy = True

        try:
            if not self.warehouse.has_stock(name):
                self.on_update("ERROR: No stock")
                return

            slot = self.grid.find_slot_with_product(name)
            if not slot:
                self.on_update("ERROR: Not found")
                return

            self.machine.send_pallet()
            self.machine.wait_for_state(STATE_AT_IMAGING)

            self.machine.release_from_imaging()
            self.machine.wait_for_state(STATE_AT_SLOT)

            self.on_update(f"Retrieving from {slot.label()}")
            self.machine.transfer_item(slot.x, slot.y, PALLET_X, PALLET_Y)

            self.machine.return_pallet()
            self.machine.wait_for_state(STATE_AT_HOME)

            slot.product = None
            msg = self.warehouse.remove_item(name)
            self.on_update(msg)

        finally:
            self.busy = False

# =============================================================================
# UI
# =============================================================================

class App(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("WMS Tier 1")
        self.geometry("500x400")

        self.controller = WMSController(self.update_status)

        self.entry = tk.Entry(self)
        self.entry.pack()

        tk.Button(self, text="Receive", command=self.receive).pack()
        tk.Button(self, text="Dispatch", command=self.dispatch).pack()

        self.log = tk.Text(self)
        self.log.pack(expand=True, fill="both")

        self.controller.connect()

    def update_status(self, msg):
        self.log.insert("end", msg + "\n")
        self.log.see("end")

    def receive(self):
        self.controller.receive_block(self.entry.get())

    def dispatch(self):
        self.controller.dispatch_block(self.entry.get())

# =============================================================================
# MAIN
# =============================================================================

if __name__ == "__main__":
    app = App()
    app.mainloop()