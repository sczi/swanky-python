from swanky_python import view


class Grid:
    def __init__(self, string):
        self.grid = {}
        self.rows, self.cols = 0, 0
        for i, row in enumerate(string.splitlines()):
            self.rows = max(i + 1, self.rows)
            for j, char in enumerate(row):
                self.grid[i, j] = char
                self.cols = max(j + 1, self.cols)

    @view("Grid")
    def grid_view(self):
        yield f"{self.rows}x{self.cols} grid:\n\n"
        for i in range(self.rows):
            yield "".join(self.grid.get((i, j), " ") for j in range(self.cols)) + "\n"


@view(Grid, "Cells", depth=10, options={"e": "include empty cells"})
def cells_view(grid, options):
    for (i, j), char in grid.grid.items():
        if char.strip() or 'e' in options:
            yield f"{i},{j}", char


class Game:
    def __init__(self, grid=None):
        self.grid = grid

    @view("Cells", forward="Cells")
    def cells_view(self):
        """Show the Cells view of the grid, or hide this view if there is no grid."""
        return self.grid


g = Grid("""\
OXO
XOX
XOO""")
game = Game(g)
