--!strict
-- A typed error that the CLI turns into a tig.error/v0 object and exit code.

local errors = {}

export type InspectError = {
	__inspect_error: boolean,
	code: string,
	exit_code: number,
	message: string,
	details: { [string]: any },
}

function errors.new(code: string, exitCode: number, message: string, details: { [string]: any }?): InspectError
	return {
		__inspect_error = true,
		code = code,
		exit_code = exitCode,
		message = message,
		details = details or {},
	}
end

function errors.raise(code: string, exitCode: number, message: string, details: { [string]: any }?): never
	error(errors.new(code, exitCode, message, details), 0)
end

function errors.is(e: any): boolean
	return type(e) == "table" and e.__inspect_error == true
end

return errors
