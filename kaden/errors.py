class KadenError(Exception):
    """人に見せてよいエラー。code はプログラムで見分けるための短い名前"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
