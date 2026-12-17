
def test_base():
    import plebe
    from abclib import vers
    import abclib, abclib__1_0_0

    try:
        import abclib__3_0
    except Exception as e:
        print(f'failed to load abclib 3.0')

    assert '1.0.1' == vers()
    assert '1.0.1' == abclib.vers()
    assert '1.0.0' == abclib__1_0_0.vers()
