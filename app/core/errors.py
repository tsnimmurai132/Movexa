class AppError(Exception):
    status_code = 400
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

class AuthError(AppError):
    status_code = 401

class ForbiddenError(AppError):
    status_code = 403

class NotFoundError(AppError):
    status_code = 404

class ConflictError(AppError):
    status_code = 409

class UnprocessableError(AppError):
    status_code = 422