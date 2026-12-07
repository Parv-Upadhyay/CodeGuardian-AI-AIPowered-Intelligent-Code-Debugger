"""Demo 3 - Security Vulnerability: Unsafe Code Execution via eval()."""


def evaluate_input(user_expression: str):
    """Evaluate mathematical expression from user input.
    Bug / Vulnerability: Using built-in eval() exposes the host environment to Remote Code Execution (RCE).
    """
    result = eval(user_expression)
    return result


if __name__ == "__main__":
    # Innocent call
    print("Evaluated:", evaluate_input("[1, 2, 3]"))
    # Dangerous exploit attempt
    exploit = "__import__('os').system('echo VULNERABLE')"
    print("Dangerous execution simulation...")
    evaluate_input(exploit)
