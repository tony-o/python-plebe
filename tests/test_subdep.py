def test_subdep():
    import plebe

    import deptest__1_0_0
    import deptest__2_0_0

    assert '1.0.0' == deptest__1_0_0.vers() == deptest__1_0_0.depvers()
    assert '2.0.0' == deptest__2_0_0.vers() == deptest__2_0_0.depvers()
