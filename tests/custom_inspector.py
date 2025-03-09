class Grid:
    def __init__(self, string):
        self.grid = {}
        self.rows, self.cols = 0, 0
        for i, row in enumerate(string.splitlines()):
            self.rows = max(i + 1, self.rows)
            for j, char in enumerate(row):
                self.grid[i, j] = char
                self.cols = max(j + 1, self.cols)

    def __swank_inspect__(self, inspector_state):
        output = ""
        for i in range(self.rows):
            for j in range(self.cols):
                output += self.grid.get((i, j), " ")
            output += "\n"
        inspector_state.content = [f"{self.rows}x{self.cols} grid:\n\n", output]


g = Grid("""\
OXO
XOX
XOO""")
